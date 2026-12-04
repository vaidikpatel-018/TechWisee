"""
TechWisee Content-Based Recommendation Engine.

Built with Pandas, NumPy, and Scikit-learn:
1. Separates strict mandatory constraints from weighted soft preferences.
2. Filters candidates using Pandas boolean masks so strict constraints (such as
   maximum budget or required minimum specs) are never violated.
3. Normalizes numerical category features via Scikit-learn MinMaxScaler.
4. Scores candidates using configurable category-specific feature weights combined
   with Scikit-learn cosine similarity against the user's ideal spec profile.
5. Provides diagnostic constraint-relaxation feedback whenever 0 products satisfy
   all mandatory conditions (never returns random filler products).

Note: This is a transparent rule-weighted + cosine-similarity content-based system,
not a trained machine learning model.
"""

from typing import Any, Dict, List, Tuple
import numpy as np
import pandas as pd
from sklearn.metrics.pairwise import cosine_similarity
from sklearn.preprocessing import MinMaxScaler

from backend.categories.registry import CATEGORIES
from backend.data.catalog import get_products_by_category
from backend.engine.profiler import build_tech_profile
from backend.utils import format_inr


def _find_option(question: Dict[str, Any], opt_id: Any) -> Dict[str, Any] | None:
    for opt in question.get("options", []):
        if opt["id"] == opt_id:
            return opt
    return None


def _build_dataframe(products: List[Dict[str, Any]]) -> pd.DataFrame:
    rows = []
    for p in products:
        row = {
            "id": p["id"],
            "brand": p["brand"],
            "model": p["model"],
            "price": float(p["price"]),
            "rating": float(p["rating"]),
        }
        for k, v in p["specs"].items():
            row[k] = v
        rows.append(row)
    return pd.DataFrame(rows)


def _extract_constraints(
    category_id: str,
    answers: Dict[str, Any],
    mandatory_flags: Dict[str, bool],
) -> List[Dict[str, Any]]:
    """Build structured mandatory constraint descriptors with Pandas masks."""
    cat = CATEGORIES[category_id]
    q_map = {q["id"]: q for q in cat["questionnaire"]}
    constraints: List[Dict[str, Any]] = []

    # 1. Budget constraint
    budget_q = q_map.get("budget")
    if budget_q and answers.get("budget"):
        opt = _find_option(budget_q, answers["budget"])
        max_price = opt.get("max_price", 9999999) if opt else 9999999
        if max_price < 9999999 and mandatory_flags.get("budget", True):
            constraints.append({
                "field": "price",
                "question_id": "budget",
                "label": f"Max budget {format_inr(max_price)}",
                "relax_hint": f"Increase budget above {format_inr(max_price)}",
                "fn": lambda df, mp=max_price: df["price"] <= mp,
                "gap_fn": lambda row, mp=max_price: f"{format_inr(row['price'] - mp)} over budget" if row["price"] > mp else None,
            })

    # 2. Brand strict filter (only when user toggled strict brand lock)
    raw_brands = answers.get("preferred_brands", [])
    if isinstance(raw_brands, str):
        raw_brands = [raw_brands]
    if raw_brands and "no_preference" not in raw_brands and mandatory_flags.get("preferred_brands", False):
        brands_q = q_map.get("preferred_brands")
        brand_names = []
        for bid in raw_brands:
            opt = _find_option(brands_q, bid) if brands_q else None
            if opt:
                brand_names.append(opt.get("value", opt["label"]))
        if brand_names:
            constraints.append({
                "field": "brand",
                "question_id": "preferred_brands",
                "label": f"Brands: {', '.join(brand_names)}",
                "relax_hint": "Allow other matching brands",
                "fn": lambda df, b=brand_names: df["brand"].isin(b),
                "gap_fn": lambda row, b=brand_names: f"Brand is {row['brand']}" if row["brand"] not in b else None,
            })

    # 3. Category-specific mandatory spec constraints
    if category_id == "laptops":
        if mandatory_flags.get("ram", False) and answers.get("ram") in ("8", "16", "32"):
            min_ram = int(answers["ram"])
            constraints.append({
                "field": "ram_gb",
                "question_id": "ram",
                "label": f"Minimum {min_ram} GB RAM",
                "relax_hint": f"Lower RAM requirement below {min_ram} GB",
                "fn": lambda df, r=min_ram: df["ram_gb"] >= r,
                "gap_fn": lambda row, r=min_ram: f"Has {int(row['ram_gb'])} GB RAM (needs {r} GB)" if row["ram_gb"] < r else None,
            })
        if mandatory_flags.get("storage", False) and answers.get("storage") in ("256", "512", "1024"):
            min_st = int(answers["storage"])
            constraints.append({
                "field": "storage_gb",
                "question_id": "storage",
                "label": f"Minimum {min_st} GB SSD",
                "relax_hint": f"Allow smaller SSDs under {min_st} GB",
                "fn": lambda df, s=min_st: df["storage_gb"] >= s,
                "gap_fn": lambda row, s=min_st: f"Has {int(row['storage_gb'])} GB SSD" if row["storage_gb"] < s else None,
            })
        if mandatory_flags.get("battery_need", False) and answers.get("battery_need") in ("critical", "moderate"):
            min_bat = 10.0 if answers["battery_need"] == "critical" else 7.0
            constraints.append({
                "field": "battery_hours",
                "question_id": "battery_need",
                "label": f"Battery >= {min_bat:.0f} hrs",
                "relax_hint": "Relax unplugged battery threshold",
                "fn": lambda df, b=min_bat: df["battery_hours"] >= b,
                "gap_fn": lambda row, b=min_bat: f"Battery is {row['battery_hours']:.1f}h (needs {b:.0f}h+)" if row["battery_hours"] < b else None,
            })
        if mandatory_flags.get("screen_size", False) and answers.get("screen_size"):
            opt = _find_option(q_map["screen_size"], answers["screen_size"])
            sr = opt.get("size_range") if opt else None
            if sr:
                constraints.append({
                    "field": "screen_in",
                    "question_id": "screen_size",
                    "label": f"Screen {sr[0]}\"–{sr[1]}\"",
                    "relax_hint": "Allow adjacent screen sizes",
                    "fn": lambda df, lo=sr[0], hi=sr[1]: (df["screen_in"] >= lo) & (df["screen_in"] <= hi),
                    "gap_fn": lambda row, lo=sr[0], hi=sr[1]: f"{row['screen_in']}\" screen outside {lo}\"–{hi}\"" if not (lo <= row["screen_in"] <= hi) else None,
                })

    elif category_id == "smartphones":
        if mandatory_flags.get("battery_need", False) and answers.get("battery_need") in ("critical", "standard"):
            min_mah = 4800 if answers["battery_need"] == "critical" else 4000
            constraints.append({
                "field": "battery_mah",
                "question_id": "battery_need",
                "label": f"Battery >= {min_mah:,} mAh",
                "relax_hint": f"Allow phones below {min_mah:,} mAh",
                "fn": lambda df, m=min_mah: df["battery_mah"] >= m,
                "gap_fn": lambda row, m=min_mah: f"{int(row['battery_mah']):,} mAh battery" if row["battery_mah"] < m else None,
            })
        if mandatory_flags.get("storage", False) and answers.get("storage") in ("128", "256", "512"):
            min_st = int(answers["storage"])
            constraints.append({
                "field": "storage_gb",
                "question_id": "storage",
                "label": f"Storage >= {min_st} GB",
                "relax_hint": f"Allow storage under {min_st} GB",
                "fn": lambda df, s=min_st: df["storage_gb"] >= s,
                "gap_fn": lambda row, s=min_st: f"Has {int(row['storage_gb'])} GB storage" if row["storage_gb"] < s else None,
            })
        if mandatory_flags.get("display_pref", False) and answers.get("display_pref"):
            opt = _find_option(q_map["display_pref"], answers["display_pref"])
            sr = opt.get("size_range") if opt else None
            if sr:
                constraints.append({
                    "field": "screen_in",
                    "question_id": "display_pref",
                    "label": f"Display {sr[0]}\"–{sr[1]}\"",
                    "relax_hint": "Include other screen sizes",
                    "fn": lambda df, lo=sr[0], hi=sr[1]: (df["screen_in"] >= lo) & (df["screen_in"] <= hi),
                    "gap_fn": lambda row, lo=sr[0], hi=sr[1]: f"{row['screen_in']}\" display" if not (lo <= row["screen_in"] <= hi) else None,
                })

    elif category_id == "televisions":
        if mandatory_flags.get("screen_size", False) and answers.get("screen_size"):
            opt = _find_option(q_map["screen_size"], answers["screen_size"])
            sr = opt.get("size_range") if opt else None
            if sr:
                constraints.append({
                    "field": "size_in",
                    "question_id": "screen_size",
                    "label": f"TV size {sr[0]}\"–{sr[1]}\"",
                    "relax_hint": "Allow nearby TV screen sizes",
                    "fn": lambda df, lo=sr[0], hi=sr[1]: (df["size_in"] >= lo) & (df["size_in"] <= hi),
                    "gap_fn": lambda row, lo=sr[0], hi=sr[1]: f"{int(row['size_in'])}\" screen" if not (lo <= row["size_in"] <= hi) else None,
                })

    elif category_id == "monitors":
        if mandatory_flags.get("usbc_need", False) and answers.get("usbc_need") == "yes":
            constraints.append({
                "field": "usbc_pd_watts",
                "question_id": "usbc_need",
                "label": "USB-C Power Delivery >= 65W",
                "relax_hint": "Include DisplayPort/HDMI-only monitors",
                "fn": lambda df: df["usbc_pd_watts"] >= 65,
                "gap_fn": lambda row: "No 65W+ USB-C PD" if row["usbc_pd_watts"] < 65 else None,
            })

    elif category_id == "headphones":
        if mandatory_flags.get("connectivity", False) and answers.get("connectivity") in ("wireless", "wired"):
            conn = answers["connectivity"]
            col = "is_wireless" if conn == "wireless" else "is_wired"
            constraints.append({
                "field": col,
                "question_id": "connectivity",
                "label": f"Strictly {conn.title()}",
                "relax_hint": f"Allow non-{conn} options",
                "fn": lambda df, c=col: df[c] == True,
                "gap_fn": lambda row, c=col, cn=conn: f"Not {cn}" if not bool(row[c]) else None,
            })

    elif category_id == "microphones":
        # Default mandatory=True for USB/XLR compatibility
        if mandatory_flags.get("connection", True) and answers.get("connection") in ("usb", "xlr"):
            conn = answers["connection"]
            col = "supports_usb" if conn == "usb" else "supports_xlr"
            constraints.append({
                "field": col,
                "question_id": "connection",
                "label": f"Supports {conn.upper()}",
                "relax_hint": f"Include mics without {conn.upper()}",
                "fn": lambda df, c=col: df[c] == True,
                "gap_fn": lambda row, c=col, cn=conn: f"Lacks {cn.upper()} output" if not bool(row[c]) else None,
            })

    return constraints


def _compute_dynamic_weights(category_id: str, answers: Dict[str, Any]) -> Dict[str, float]:
    """Combine base weights, usage overrides, and user preference modifiers."""
    sc = CATEGORIES[category_id]["scoring_config"]
    usage = answers.get("usage", "")
    weights = dict(sc.get("usage_weight_overrides", {}).get(usage, sc["base_weights"]))

    # Priority adjustments for laptops
    if category_id == "laptops":
        prio = answers.get("priority")
        if prio == "performance":
            weights["cpu_score"] = weights.get("cpu_score", 0.2) + 0.14
            weights["gpu_score"] = weights.get("gpu_score", 0.1) + 0.10
        elif prio == "battery":
            weights["battery_hours"] = weights.get("battery_hours", 0.15) + 0.18
        elif prio == "portability":
            weights["portability_score"] = weights.get("portability_score", 0.12) + 0.20
        elif prio == "display":
            weights["display_score"] = weights.get("display_score", 0.14) + 0.18

        gfx = answers.get("graphics")
        if gfx == "heavy":
            weights["gpu_score"] = weights.get("gpu_score", 0.15) + 0.18
        elif gfx == "light":
            weights["gpu_score"] = max(0.02, weights.get("gpu_score", 0.1) * 0.4)

    elif category_id == "smartphones":
        cam = answers.get("camera_need")
        if cam == "pro":
            weights["camera_score"] = weights.get("camera_score", 0.24) + 0.16
        elif cam == "basic":
            weights["camera_score"] = max(0.06, weights.get("camera_score", 0.2) * 0.5)

    elif category_id == "televisions":
        light = answers.get("room_light")
        if light == "bright":
            weights["brightness_score"] = weights.get("brightness_score", 0.25) + 0.16
        elif light == "dark":
            weights["contrast_score"] = weights.get("contrast_score", 0.25) + 0.16

    elif category_id == "headphones":
        anc = answers.get("anc_need")
        if anc == "strong":
            weights["anc_score"] = weights.get("anc_score", 0.2) + 0.18
        elif anc == "none":
            weights["anc_score"] = 0.0
            weights["sound_score"] = weights.get("sound_score", 0.3) + 0.14

    elif category_id == "microphones":
        if answers.get("room_noise") == "noisy":
            weights["noise_rejection_score"] = weights.get("noise_rejection_score", 0.3) + 0.18

    total = sum(max(0.0, v) for v in weights.values()) or 1.0
    return {k: max(0.0, v) / total for k, v in weights.items()}


def _build_personalized_reasons(
    category_id: str,
    product: Dict[str, Any],
    answers: Dict[str, Any],
    profile: Dict[str, Any],
    score_breakdown: Dict[str, float],
) -> List[str]:
    """Generate clear, factual reasons grounded strictly in the product's actual specs."""
    specs = product["specs"]
    reasons: List[str] = []

    if profile["budget_strict"] and product["price"] <= profile["max_price"]:
        margin = profile["max_price"] - product["price"]
        is_demo = bool(product.get("is_demo", True))
        ref_type = product.get("reference_price_type", "demo_reference")
        ref_verified = product.get("reference_price_verification", "unverified") == "verified" and not is_demo
        if ref_verified:
            if margin >= 5000:
                reasons.append(f"Fits within your {format_inr(profile['max_price'])} ceiling ({format_inr(margin)} headroom)")
            else:
                reasons.append(f"Stays within your {format_inr(profile['max_price'])} maximum budget")
        elif ref_type == "importer_estimate" or product.get("lifecycle_status") == "regional_import":
            reasons.append(
                f"Estimated import price ({format_inr(product['price'])}, demo) sits within your {format_inr(profile['max_price'])} target"
            )
        elif margin >= 5000:
            reasons.append(
                f"Within your {format_inr(profile['max_price'])} ceiling based on demo reference price ({format_inr(margin)} below limit)"
            )
        else:
            reasons.append(
                f"Within your {format_inr(profile['max_price'])} limit based on demo reference price"
            )

    if category_id == "laptops":
        if answers.get("ram") in ("16", "32") and specs["ram_gb"] >= int(answers["ram"]):
            reasons.append(f"Meets your {answers['ram']} GB RAM target ({specs['ram_gb']} GB equipped)")
        if answers.get("usage") == "gaming" and specs["gpu_score"] >= 7.0:
            reasons.append(f"Dedicated {specs['gpu_label']} paired with a {specs['refresh_hz']}Hz screen")
        elif answers.get("usage") == "programming":
            reasons.append(f"{specs['cpu_label']} CPU with {specs['ram_gb']} GB RAM for smooth local builds")
        elif answers.get("usage") == "creative" and specs.get("is_oled_or_wide_gamut"):
            reasons.append(f"Wide-gamut {specs['display_label']} suited for color-sensitive work")
        if specs["battery_hours"] >= 11.0:
            reasons.append(f"Long {specs['battery_hours']:.1f}-hour estimated unplugged endurance")
        if specs["weight_kg"] <= 1.35:
            reasons.append(f"Easy daily carry at just {specs['weight_kg']:.2f} kg")

    elif category_id == "smartphones":
        if answers.get("usage") == "photography" or answers.get("camera_need") == "pro":
            reasons.append(f"Versatile camera hardware ({specs['camera_label']})")
        if specs["battery_mah"] >= 4800:
            reasons.append(f"High-capacity {specs['battery_mah']:,} mAh cell for heavy days")
        if specs["software_years"] >= 6:
            reasons.append(f"Long {specs['software_years']}-year OS & security update horizon")
        if specs["perf_score"] >= 9.0:
            reasons.append(f"Flagship {specs['chipset']} performance headroom")

    elif category_id == "televisions":
        reasons.append(f"{specs['size_in']}\" {specs['panel_type']} panel at {specs['refresh_hz']}Hz")
        if answers.get("room_light") == "bright" and specs["brightness_score"] >= 8.8:
            reasons.append("High peak brightness cuts cleanly through sunlit living rooms")
        elif answers.get("room_light") == "dark" and specs["contrast_score"] >= 9.5:
            reasons.append("Self-lit pixel contrast excels in dim cinema rooms")
        if answers.get("usage") == "gaming" and specs["hdmi_21_ports"] >= 2:
            reasons.append(f"{specs['hdmi_21_ports']}x HDMI 2.1 ports for 4K120 VRR console play")

    elif category_id == "monitors":
        reasons.append(f"{specs['size_in']}\" {specs['resolution_label']} {specs['panel_type']} ({specs['color_gamut_pct']}% DCI-P3)")
        if specs["usbc_pd_watts"] >= 65:
            reasons.append(f"Single-cable {specs['usbc_pd_watts']}W USB-C laptop charging & hub")
        if specs["refresh_hz"] >= 144:
            reasons.append(f"Fluid {specs['refresh_hz']}Hz motion clarity")

    elif category_id == "cameras":
        reasons.append(f"{specs['sensor_format']} sensor with {specs['video_label']}")
        if specs["ibis_stops"] >= 5.0:
            reasons.append(f"{specs['ibis_stops']}-stop in-body stabilization for handheld shots")
        if specs["weight_g"] <= 500:
            reasons.append(f"Compact {specs['weight_g']} g travel-friendly body")

    elif category_id == "headphones":
        reasons.append(f"{specs['form_factor']} — {specs['sound_profile']} tuning")
        if specs["anc_score"] >= 8.8:
            reasons.append("High-attenuation ANC ideal for transit and busy offices")
        if specs["battery_hours"] >= 30 and specs["is_wireless"]:
            reasons.append(f"{specs['battery_hours']}-hour wireless playback endurance")

    elif category_id == "microphones":
        reasons.append(f"{specs['capsule_type']} capsule with {specs['connection_type']} routing")
        if specs["noise_rejection_score"] >= 8.5:
            reasons.append("Strong off-axis room & keyboard noise rejection")

    else:
        # Generic fallback from top highlights for keyboards, mice, speakers, tablets, gaming
        reasons.extend(product["highlights"][:2])

    if product["brand"] in profile["preferred_brands"]:
        reasons.append(f"Matches your preferred brand ({product['brand']})")

    # Deduplicate and keep crisp 3 reasons
    seen = set()
    clean_reasons = []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            clean_reasons.append(r)
    if not clean_reasons:
        clean_reasons = product["highlights"][:3]
    return clean_reasons[:3]


def recommend_products(
    category_id: str,
    answers: Dict[str, Any],
    mandatory_flags: Dict[str, bool] | None = None,
    limit: int = 8,
) -> Dict[str, Any]:
    """Run full Pandas + NumPy + Scikit-learn recommendation pipeline."""
    if category_id not in CATEGORIES:
        raise ValueError(f"Unknown category: {category_id}")

    flags = mandatory_flags or {}
    # Ensure budget defaults to mandatory unless explicitly unchecked
    if "budget" not in flags:
        flags["budget"] = True
    if category_id == "microphones" and "connection" not in flags:
        flags["connection"] = True

    profile = build_tech_profile(category_id, answers, flags)
    products = get_products_by_category(category_id)
    product_map = {p["id"]: p for p in products}
    df = _build_dataframe(products)

    constraints = _extract_constraints(category_id, answers, flags)

    # Step 3: Filter mandatory constraints
    mask = pd.Series(True, index=df.index)
    for c in constraints:
        mask = mask & c["fn"](df)

    filtered_df = df[mask].copy()

    # Step 4: Intelligent fallback diagnostics when 0 products match strictly
    if filtered_df.empty:
        diagnostics = []
        for idx, c in enumerate(constraints):
            other_mask = pd.Series(True, index=df.index)
            for j, other in enumerate(constraints):
                if j != idx:
                    other_mask = other_mask & other["fn"](df)
            unlocked_count = int(other_mask.sum())
            diagnostics.append({
                "question_id": c["question_id"],
                "constraint": c["label"],
                "relax_hint": c["relax_hint"],
                "unlocks_count": unlocked_count,
            })

        # Rank near-misses by fewest violated constraints + price proximity
        near_matches = []
        for _, row in df.iterrows():
            gaps = []
            for c in constraints:
                gap_msg = c["gap_fn"](row)
                if gap_msg:
                    gaps.append(gap_msg)
            p = product_map[row["id"]]
            near_matches.append((len(gaps), abs(row["price"] - profile["max_price"]), p, gaps))
        near_matches.sort(key=lambda item: (item[0], item[1]))

        return {
            "category_id": category_id,
            "profile": profile,
            "total_catalog_count": len(products),
            "matched_count": 0,
            "recommendations": [],
            "fallback": {
                "triggered": True,
                "message": "No demonstration products satisfy every strict requirement simultaneously.",
                "active_constraints": [c["label"] for c in constraints],
                "diagnostics": diagnostics,
                "relaxed_alternatives": [
                    {
                        **p,
                        "violated_constraints": gaps,
                    }
                    for _, _, p, gaps in near_matches[:3]
                ],
            },
            "methodology": {
                "engine": "TechWisee Content-Based Engine (Pandas + NumPy + Scikit-learn Cosine Similarity)",
                "is_trained_ml": False,
                "active_weights": _compute_dynamic_weights(category_id, answers),
            },
        }

    # Step 5: Feature normalization via Scikit-learn MinMaxScaler on full category range
    weights = _compute_dynamic_weights(category_id, answers)
    feature_cols = [col for col in weights.keys() if col in df.columns and weights[col] > 0]

    raw_matrix = df[feature_cols].astype(float).values
    scaler = MinMaxScaler()
    norm_full = scaler.fit_transform(raw_matrix)

    # Handle constant columns cleanly
    for j in range(norm_full.shape[1]):
        if np.ptp(raw_matrix[:, j]) == 0:
            norm_full[:, j] = 0.75

    norm_df = pd.DataFrame(norm_full, columns=feature_cols, index=df["id"])

    # Ideal user target vector weighted for cosine similarity
    weight_vec = np.array([weights[c] for c in feature_cols], dtype=float)
    user_target = np.ones((1, len(feature_cols)), dtype=float)
    sqrt_w = np.sqrt(weight_vec)

    cand_vecs = norm_df.loc[filtered_df["id"]].values
    cos_sims = cosine_similarity(cand_vecs * sqrt_w, user_target * sqrt_w).flatten()

    # Step 6: Compute weighted score + soft preference bonuses
    scored_results: List[Tuple[float, Dict[str, Any]]] = []
    preferred_brands = set(profile["preferred_brands"])

    for idx, (_, row) in enumerate(filtered_df.iterrows()):
        pid = row["id"]
        p = product_map[pid]
        specs = p["specs"]
        feat_vals = norm_df.loc[pid].values

        weighted_score = float(np.dot(feat_vals, weight_vec) * 100.0)
        sim_score = float(cos_sims[idx] * 100.0)

        bonus = 0.0
        if p["brand"] in preferred_brands:
            bonus += 5.5

        # Soft preference alignments (never violate mandatory rules)
        if category_id == "laptops":
            if answers.get("ram") in ("16", "32") and specs["ram_gb"] >= int(answers["ram"]):
                bonus += 3.0
            if answers.get("storage") in ("512", "1024") and specs["storage_gb"] >= int(answers["storage"]):
                bonus += 2.0
            if answers.get("screen_size") == "compact" and 13.0 <= specs["screen_in"] <= 14.5:
                bonus += 3.0
            elif answers.get("screen_size") == "medium" and 14.6 <= specs["screen_in"] <= 16.5:
                bonus += 3.0
            elif answers.get("screen_size") == "large" and specs["screen_in"] >= 16.0:
                bonus += 3.0
            deals = answers.get("dealbreakers", [])
            if isinstance(deals, list):
                if "lightweight" in deals and specs["weight_kg"] <= 1.5:
                    bonus += 4.0
                if "oled_or_color" in deals and specs.get("is_oled_or_wide_gamut"):
                    bonus += 3.5
                if "quiet" in deals and specs.get("is_quiet"):
                    bonus += 3.5
                if "upgradeable" in deals and specs.get("is_upgradeable"):
                    bonus += 4.5
        elif category_id == "smartphones":
            if answers.get("camera_need") == "pro" and specs.get("has_telephoto"):
                bonus += 4.5
            if answers.get("storage") in ("128", "256", "512") and specs["storage_gb"] >= int(answers["storage"]):
                bonus += 3.0
            if answers.get("battery_need") == "critical" and specs["battery_mah"] >= 4800:
                bonus += 4.0
            elif answers.get("battery_need") == "standard" and specs["battery_mah"] >= 4000:
                bonus += 2.0
            if answers.get("display_pref") == "compact" and specs["screen_in"] <= 6.36:
                bonus += 5.0
            elif answers.get("display_pref") == "large" and specs["screen_in"] >= 6.6:
                bonus += 4.5
        elif category_id == "televisions":
            if answers.get("panel_pref") == "oled" and "OLED" in specs["panel_type"]:
                bonus += 6.0
            elif answers.get("panel_pref") == "miniled" and "Mini-LED" in specs["panel_type"]:
                bonus += 6.0
            size_choice = answers.get("screen_size")
            if size_choice == "compact" and 42 <= specs["size_in"] <= 50:
                bonus += 5.5
            elif size_choice == "standard" and 54 <= specs["size_in"] <= 58:
                bonus += 5.5
            elif size_choice == "large" and 64 <= specs["size_in"] <= 68:
                bonus += 5.5
            elif size_choice == "xl" and specs["size_in"] >= 74:
                bonus += 6.0
        elif category_id == "monitors":
            if answers.get("usbc_need") == "yes" and specs["usbc_pd_watts"] >= 65:
                bonus += 6.0
        elif category_id == "cameras":
            if answers.get("video_res") == "4k60" and specs["video_score"] >= 8.5:
                bonus += 5.0
            elif answers.get("video_res") == "4k30" and specs["video_score"] >= 6.5:
                bonus += 2.5
            if answers.get("experience") == "beginner" and specs["weight_g"] <= 500:
                bonus += 3.5
            elif answers.get("experience") == "pro" and specs["sensor_score"] >= 8.8:
                bonus += 3.5
        elif category_id == "headphones":
            conn = answers.get("connectivity")
            if conn == "wireless" and specs["is_wireless"]:
                bonus += 5.0
            elif conn == "wired" and specs["is_wired"]:
                bonus += 5.0
            if answers.get("anc_need") == "none" and "Open-Back" in specs["form_factor"]:
                bonus += 4.5
        elif category_id == "microphones":
            conn = answers.get("connection")
            if conn == "usb" and specs.get("supports_usb"):
                bonus += 4.0
            elif conn == "xlr" and specs.get("supports_xlr"):
                bonus += 4.0
            if answers.get("room_noise") == "noisy" and "Dynamic" in specs["capsule_type"]:
                bonus += 5.0

        # Value efficiency nudge when budget priority or tight budget
        if profile["max_price"] < 9999999:
            headroom_ratio = max(0.0, (profile["max_price"] - p["price"]) / profile["max_price"])
            value_weight = 4.5 if answers.get("priority") == "value" else 1.5
            bonus += headroom_ratio * value_weight

        bonus += max(0.0, (p["rating"] - 4.2) * 2.5)

        final_score = int(min(99, max(52, round(0.66 * weighted_score + 0.22 * sim_score + bonus))))

        breakdown = {
            "Weighted Spec Fit": round(weighted_score, 1),
            "Cosine Alignment": round(sim_score, 1),
            "Preference Bonus": round(bonus, 1),
        }

        reasons = _build_personalized_reasons(category_id, p, answers, profile, breakdown)

        scored_results.append((
            final_score + (p["rating"] * 0.01),
            {
                **p,
                "match_score": final_score,
                "score_breakdown": breakdown,
                "reasons": reasons,
            },
        ))

    scored_results.sort(key=lambda item: item[0], reverse=True)
    top_items = [item[1] for item in scored_results[:max(5, min(10, limit))]]

    return {
        "category_id": category_id,
        "profile": profile,
        "total_catalog_count": len(products),
        "matched_count": len(filtered_df),
        "recommendations": top_items,
        "fallback": {"triggered": False},
        "methodology": {
            "engine": "TechWisee Content-Based Engine (Pandas Filtering + MinMax Normalization + Scikit-learn Cosine Similarity)",
            "is_trained_ml": False,
            "active_weights": {k: round(v, 3) for k, v in weights.items()},
        },
    }
