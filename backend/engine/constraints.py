"""
Capability-Aware Hard Constraint Extraction & Evaluation (Step 2C).

Enforces strict mandatory filters over canonical capabilities, objective
specifications, `spec_field_states`, and verified effective pricing:
- Distinguishes `confirmed_pass`, `confirmed_fail`, and `unknown` cleanly.
- Never treats unknown essential capabilities or missing specifications as confirmed matches.
- Enforces hardware capability rules (e.g. wireless/microphone requirements in headphones,
  portable battery requirements in portable speakers, USB/XLR compatibility in microphones).
- Never coerces missing values to sentinels such as 0 or 99.
"""

import math
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.categories.registry import CATEGORIES
from backend.categories.spec_schemas import EXTERNAL_CATEGORY_SPEC_SCHEMAS
from backend.data.compat import LEGACY_TO_CANONICAL_KEY_MAP, get_field_state, get_spec_or_eval, is_external_product
from backend.engine.objective_features import gaming_platform_matches, gpu_dedication_state, objective_spec, panel_is_oled
from backend.utils import format_inr


def evaluate_capability(product: Dict[str, Any], cap_key: str) -> str:
    """
    Return three-valued capability state: 'confirmed_true' | 'confirmed_false' | 'unknown'.

    Reads canonical `capabilities`, `spec_field_states`, and falls back to derived specs
    strictly when state is `'present'`. Missing/invalid/not_applicable remain `'unknown'`.
    """
    state = get_field_state(product, cap_key)
    caps = product.get("capabilities") or {}
    if is_external_product(product):
        if state in ("invalid", "not_applicable"):
            return "unknown"
        if product.get("field_provenance") is not None:
            caps = {}  # get_spec_or_eval checks the selected configuration observation.
        if (cap_key == "is_oled_or_wide_gamut" and product.get("category") == "laptops"
                and panel_is_oled(product)):
            explicit = caps.get(cap_key, get_spec_or_eval(product, cap_key)) if state == "present" else None
            return "unknown" if explicit is False else "confirmed_true"

    if cap_key in caps:
        val = caps[cap_key]
        if state in ("missing", "invalid") or val is None:
            return "unknown"
        if isinstance(val, bool):
            return "confirmed_true" if val else "confirmed_false"

    if state in ("missing", "invalid"):
        return "unknown"

    derived = get_spec_or_eval(product, cap_key)
    if isinstance(derived, bool):
        return "confirmed_true" if derived else "confirmed_false"
    return "unknown"


def evaluate_numeric_spec(product: Dict[str, Any], key: str) -> Tuple[str, Optional[float]]:
    """
    Resolve numeric specification strictly without zero/sentinel impersonation.
    Returns `(state, float_val)` where valid finite numbers (including genuine 0)
    have `state == 'present'`, and unknown/missing/invalid/not_applicable return `(state, None)`.
    """
    state = get_field_state(product, key)
    if state in ("missing", "invalid", "not_applicable"):
        return state, None

    category = product.get("category")
    schema = EXTERNAL_CATEGORY_SPEC_SCHEMAS.get(category)
    if schema and is_external_product(product):
        canonical_key = LEGACY_TO_CANONICAL_KEY_MAP.get(category, {}).get(key, key)
        definition = schema.field_map().get(canonical_key)
        if definition and definition.data_type in ("float", "int"):
            value = objective_spec(product, canonical_key)
            return ("present", value) if value is not None else ("invalid", None)

    raw = get_spec_or_eval(product, key)
    if raw is None or isinstance(raw, bool):
        return ("missing" if raw is None else "invalid"), None

    try:
        val = float(raw)
    except (TypeError, ValueError, OverflowError):
        return "invalid", None

    if math.isnan(val) or math.isinf(val):
        return "invalid", None
    return "present", val


def _find_option(question: Optional[Dict[str, Any]], opt_id: Any) -> Optional[Dict[str, Any]]:
    if not question:
        return None
    for opt in question.get("options", []):
        if opt.get("id") == opt_id:
            return opt
    return None


def _make_min_numeric_constraint(
    question_id: str,
    field: str,
    label: str,
    relax_hint: str,
    threshold: float,
    unit: str,
    friendly_name: str,
    *,
    external_threshold: float | None = None,
) -> Dict[str, Any]:
    def eval_fn(product: Dict[str, Any], price_info: Dict[str, Any]) -> Tuple[str, Optional[str]]:
        _ = price_info
        minimum = external_threshold if external_threshold is not None and is_external_product(product) else threshold
        state, val = evaluate_numeric_spec(product, field)
        if state != "present" or val is None:
            return "unknown", f"{friendly_name} specification is {state} (cannot confirm >= {minimum:g}{unit})"
        if val >= minimum:
            return "pass", None
        return "fail", f"Has {val:g}{unit} (needs {minimum:g}{unit}+)"

    return {
        "question_id": question_id,
        "field": field,
        "label": label,
        "relax_hint": relax_hint,
        "eval_fn": eval_fn,
    }


def _make_range_constraint(
    question_id: str,
    field: str,
    label: str,
    relax_hint: str,
    lo: float,
    hi: float,
    unit: str,
    friendly_name: str,
) -> Dict[str, Any]:
    def eval_fn(product: Dict[str, Any], price_info: Dict[str, Any]) -> Tuple[str, Optional[str]]:
        _ = price_info
        state, val = evaluate_numeric_spec(product, field)
        if state != "present" or val is None:
            return "unknown", f"{friendly_name} is {state} (cannot verify range {lo:g}-{hi:g}{unit})"
        if lo <= val <= hi:
            return "pass", None
        return "fail", f"{val:g}{unit} outside {lo:g}-{hi:g}{unit}"

    return {
        "question_id": question_id,
        "field": field,
        "label": label,
        "relax_hint": relax_hint,
        "eval_fn": eval_fn,
    }


def _make_capability_constraint(
    question_id: str,
    cap_key: str,
    label: str,
    relax_hint: str,
    confirmed_fail_msg: str,
    unknown_msg: str,
    extra_check: Optional[Callable[[Dict[str, Any]], Tuple[str, Optional[str]]]] = None,
) -> Dict[str, Any]:
    def eval_fn(product: Dict[str, Any], price_info: Dict[str, Any]) -> Tuple[str, Optional[str]]:
        _ = price_info
        cap_state = evaluate_capability(product, cap_key)
        if cap_state == "confirmed_true":
            return "pass", None
        if cap_state == "confirmed_false":
            return "fail", confirmed_fail_msg
        if extra_check is not None:
            return extra_check(product)
        return "unknown", unknown_msg

    return {
        "question_id": question_id,
        "field": cap_key,
        "label": label,
        "relax_hint": relax_hint,
        "eval_fn": eval_fn,
    }


def _dedicated_gpu_from_specs(product: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    state = gpu_dedication_state(product)
    if state == "confirmed_true":
        return "pass", None
    if state == "confirmed_false":
        return "fail", "Integrated graphics only"
    if product.get("data_origin") == "external" or product.get("is_demo") is False:
        return "unknown", "Dedicated GPU capability unconfirmed"
    if get_field_state(product, "gpu_label") == "present":
        label = str(get_spec_or_eval(product, "gpu_label", "") or "").lower()
        if "integrated" in label:
            return "fail", "Integrated graphics only"
        if any(token in label for token in ("rtx", "gtx", "radeon rx", "radeon pro", "arc pro")):
            return "pass", None
    return "unknown", "Dedicated GPU capability unconfirmed"


def extract_constraints(
    category_id: str,
    answers: Dict[str, Any],
    mandatory_flags: Dict[str, bool],
    budget_info: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """
    Build all active mandatory & capability hard constraints for a recommendation query.
    """
    cat = CATEGORIES[category_id]
    q_map = {q["id"]: q for q in cat["questionnaire"]}
    constraints: List[Dict[str, Any]] = []

    # 1. Budget constraint (respects strict zero-tolerance vs adaptive flexible max permitted)
    if budget_info.get("has_budget_limit"):
        target_price = float(budget_info["target_price"])
        permitted_max = float(budget_info["permitted_max_price"])
        is_strict = bool(budget_info["budget_strict"])
        limit_label = (
            f"Max budget {format_inr(int(round(target_price)))}"
            if is_strict
            else f"Budget target {format_inr(int(round(target_price)))} (flex up to {format_inr(int(round(permitted_max)))})"
        )

        def eval_budget(product: Dict[str, Any], price_info: Dict[str, Any], mp=permitted_max) -> Tuple[str, Optional[str]]:
            if not price_info.get("has_price") or price_info.get("effective_price") is None:
                return "unknown", "Price is unavailable or unverified"
            if is_external_product(product):
                if not price_info.get("is_verified_offer"):
                    return "unknown", "Current retail price is unverified"
                pub_caps = (product.get("publication") or {}).get("capabilities") or {}
                if pub_caps and pub_caps.get("verified_budget_recommendations") is not True:
                    return "unknown", "Verified budget recommendation capability is not cleared"
            eff = float(price_info["effective_price"])
            if eff <= mp:
                return "pass", None
            return "fail", f"{format_inr(int(round(eff - mp)))} above budget guardrail"

        constraints.append({
            "question_id": "budget",
            "field": "price",
            "label": limit_label,
            "relax_hint": f"Increase budget above {format_inr(int(round(target_price)))}",
            "eval_fn": eval_budget,
        })

    # 2. Strict Preferred Brands filter (when mandatory toggle explicitly enabled)
    raw_brands = answers.get("preferred_brands", [])
    if isinstance(raw_brands, str):
        raw_brands = [raw_brands]
    if raw_brands and "no_preference" not in raw_brands and mandatory_flags.get("preferred_brands", False):
        brands_q = q_map.get("preferred_brands")
        brand_names = []
        for bid in raw_brands:
            opt = _find_option(brands_q, bid) if brands_q else None
            brand_names.append(opt.get("value", opt["label"]) if opt else str(bid))
        if brand_names:
            allowed = {b.lower() for b in brand_names}

            def eval_brand(product: Dict[str, Any], price_info: Dict[str, Any], allow=allowed) -> Tuple[str, Optional[str]]:
                _ = price_info
                b = str(product.get("brand") or "").strip()
                if not b:
                    return "unknown", "Brand missing from record"
                if b.lower() in allow:
                    return "pass", None
                return "fail", f"Brand is {b}"

            constraints.append({
                "question_id": "preferred_brands",
                "field": "brand",
                "label": f"Brands: {', '.join(brand_names)}",
                "relax_hint": "Allow other matching brands",
                "eval_fn": eval_brand,
            })

    # 3. Category-specific numeric & capability hard constraints
    if category_id == "laptops":
        if mandatory_flags.get("ram", False) and str(answers.get("ram", "")) in ("8", "16", "32", "64"):
            min_ram = int(answers["ram"])
            constraints.append(_make_min_numeric_constraint(
                "ram", "ram_gb", f"Minimum {min_ram} GB RAM",
                f"Lower RAM requirement below {min_ram} GB",
                min_ram, " GB", "RAM",
            ))
        if mandatory_flags.get("storage", False) and str(answers.get("storage", "")) in ("256", "512", "1024", "2048"):
            min_st = int(answers["storage"])
            constraints.append(_make_min_numeric_constraint(
                "storage", "storage_gb", f"Minimum {min_st} GB SSD",
                f"Allow smaller SSDs under {min_st} GB",
                min_st, " GB", "Storage",
                external_threshold={1024: 1000, 2048: 2000}.get(min_st),
            ))
        if mandatory_flags.get("battery_need", False) and answers.get("battery_need") in ("critical", "moderate"):
            min_bat = 10.0 if answers["battery_need"] == "critical" else 7.0
            constraints.append(_make_min_numeric_constraint(
                "battery_need", "battery_hours", f"Battery >= {min_bat:.0f} hrs",
                "Relax unplugged battery threshold",
                min_bat, "h", "Battery life",
            ))
        if mandatory_flags.get("screen_size", False) and answers.get("screen_size"):
            opt = _find_option(q_map.get("screen_size"), answers["screen_size"])
            sr = opt.get("size_range") if opt else None
            if sr:
                constraints.append(_make_range_constraint(
                    "screen_size", "screen_in", f"Screen {sr[0]}\"-{sr[1]}\"",
                    "Allow adjacent screen sizes",
                    float(sr[0]), float(sr[1]), '"', "Screen size",
                ))
        if bool(answers.get("require_dedicated_gpu")) or bool(mandatory_flags.get("dedicated_gpu", False)):
            constraints.append(_make_capability_constraint(
                "graphics", "has_dedicated_gpu",
                "Dedicated GPU required",
                "Allow integrated graphics laptops",
                "Integrated graphics only (no dedicated GPU)",
                "GPU capability unconfirmed",
                extra_check=_dedicated_gpu_from_specs,
            ))

    elif category_id == "smartphones":
        if mandatory_flags.get("battery_need", False) and answers.get("battery_need") in ("critical", "standard"):
            min_mah = 4800 if answers["battery_need"] == "critical" else 4000
            constraints.append(_make_min_numeric_constraint(
                "battery_need", "battery_mah", f"Battery >= {min_mah:,} mAh",
                f"Allow phones below {min_mah:,} mAh",
                min_mah, " mAh", "Battery capacity",
            ))
        if mandatory_flags.get("storage", False) and str(answers.get("storage", "")) in ("128", "256", "512", "1024"):
            min_st = int(answers["storage"])
            constraints.append(_make_min_numeric_constraint(
                "storage", "storage_gb", f"Storage >= {min_st} GB",
                f"Allow storage under {min_st} GB",
                min_st, " GB", "Storage",
                external_threshold={1024: 1000}.get(min_st),
            ))
        if mandatory_flags.get("display_pref", False) and answers.get("display_pref"):
            opt = _find_option(q_map.get("display_pref"), answers["display_pref"])
            sr = opt.get("size_range") if opt else None
            if sr:
                constraints.append(_make_range_constraint(
                    "display_pref", "screen_in", f"Display {sr[0]}\"-{sr[1]}\"",
                    "Include other screen sizes",
                    float(sr[0]), float(sr[1]), '"', "Display size",
                ))
        if bool(answers.get("require_telephoto")) or bool(mandatory_flags.get("telephoto", False)):
            constraints.append(_make_capability_constraint(
                "camera_need", "has_telephoto",
                "Dedicated telephoto camera required",
                "Include dual-camera smartphones without telephoto",
                "Lacks optical telephoto camera",
                "Telephoto camera capability unconfirmed",
            ))

    elif category_id == "televisions":
        if mandatory_flags.get("screen_size", False) and answers.get("screen_size"):
            opt = _find_option(q_map.get("screen_size"), answers["screen_size"])
            sr = opt.get("size_range") if opt else None
            if sr:
                constraints.append(_make_range_constraint(
                    "screen_size", "size_in", f"TV size {sr[0]}\"-{sr[1]}\"",
                    "Allow nearby TV screen sizes",
                    float(sr[0]), float(sr[1]), '"', "TV screen size",
                ))

    elif category_id == "monitors":
        if mandatory_flags.get("usbc_need", False) and answers.get("usbc_need") == "yes":
            def eval_usbc(product: Dict[str, Any], price_info: Dict[str, Any]) -> Tuple[str, Optional[str]]:
                _ = price_info
                state, val = evaluate_numeric_spec(product, "usbc_pd_watts")
                cap = evaluate_capability(product, "supports_usbc_power_delivery")
                if state == "present" and val is not None:
                    if val >= 65:
                        return "pass", None
                    return "fail", ("No USB-C Power Delivery port" if val == 0 else f"USB-C PD is only {val:.0f}W (needs 65W+)")
                if cap == "confirmed_false":
                    return "fail", "No USB-C Power Delivery port"
                return "unknown", "USB-C Power Delivery capability is unknown"

            constraints.append({
                "question_id": "usbc_need",
                "field": "usbc_pd_watts",
                "label": "USB-C Power Delivery >= 65W",
                "relax_hint": "Include DisplayPort/HDMI-only monitors",
                "eval_fn": eval_usbc,
            })
        if answers.get("min_refresh_hz") is not None:
            min_hz = float(answers["min_refresh_hz"])
            constraints.append(_make_min_numeric_constraint(
                "refresh_hz", "refresh_hz", f"Refresh rate >= {min_hz:g} Hz",
                f"Allow monitors below {min_hz:g} Hz",
                min_hz, " Hz", "Refresh rate",
            ))

    elif category_id == "headphones":
        conn = answers.get("connectivity")
        require_wireless = bool(answers.get("require_wireless")) or bool(mandatory_flags.get("is_wireless", False))
        strict_conn = bool(mandatory_flags.get("connectivity", False))

        if (strict_conn and conn == "wireless") or require_wireless:
            constraints.append(_make_capability_constraint(
                "connectivity", "is_wireless",
                "Wireless connectivity required",
                "Allow passive wired headphones",
                "Passive wired model without wireless capability",
                "Wireless connectivity is unconfirmed / unknown",
            ))
        elif strict_conn and conn == "wired":
            constraints.append(_make_capability_constraint(
                "connectivity", "is_wired",
                "Wired connectivity required",
                "Allow wireless-only headphones",
                "Wireless-only model (not passive wired)",
                "Wired connectivity is unconfirmed / unknown",
            ))

        # Microphone requirement: triggered explicitly OR for voice/calls focus unless explicitly relaxed
        require_mic = (
            answers.get("microphone") in ("required", "yes", True)
            or bool(answers.get("require_microphone"))
            or bool(mandatory_flags.get("microphone", False))
            or bool(mandatory_flags.get("has_microphone", False))
            or (answers.get("usage") == "calls" and mandatory_flags.get("microphone", True))
        )
        if require_mic:
            constraints.append(_make_capability_constraint(
                "microphone" if "microphone" in mandatory_flags else "usage",
                "has_microphone",
                "Built-in microphone required",
                "Allow headphones without a built-in microphone",
                "No built-in microphone (audio-only passive headphones)",
                "Microphone capability is unconfirmed / unknown",
            ))

    elif category_id == "speakers":
        # Portable speaker requirement excludes AC-mains stationary studio/hi-fi speakers AND unknown battery status
        require_portable_battery = (
            bool(answers.get("require_battery"))
            or bool(answers.get("require_portable"))
            or bool(mandatory_flags.get("is_battery_powered", False))
            or (answers.get("usage") == "portable" and mandatory_flags.get("portable", True))
        )
        if require_portable_battery:
            constraints.append(_make_capability_constraint(
                "portable" if "portable" in mandatory_flags else "usage",
                "is_battery_powered",
                "Battery-powered portability required",
                "Allow AC mains stationary speakers",
                "AC-powered stationary speaker (requires wall outlet)",
                "Battery power capability is unconfirmed / unknown",
            ))

    elif category_id == "microphones":
        if mandatory_flags.get("connection", True) and answers.get("connection") in ("usb", "xlr"):
            conn = answers["connection"]
            cap_key = "supports_usb" if conn == "usb" else "supports_xlr"
            constraints.append(_make_capability_constraint(
                "connection", cap_key,
                f"Supports {conn.upper()}",
                f"Include mics without {conn.upper()}",
                f"Lacks {conn.upper()} output",
                f"{conn.upper()} compatibility is unconfirmed / unknown",
            ))

    elif category_id == "mice":
        if answers.get("max_weight_g") is not None:
            max_w = float(answers["max_weight_g"])

            def eval_max_weight(product: Dict[str, Any], price_info: Dict[str, Any], mw=max_w) -> Tuple[str, Optional[str]]:
                _ = price_info
                state, val = evaluate_numeric_spec(product, "weight_g")
                if state != "present" or val is None:
                    return "unknown", f"Weight specification is {state} (cannot confirm <= {mw:g} g)"
                if val <= mw:
                    return "pass", None
                return "fail", f"Weighs {val:g} g (exceeds {mw:g} g target)"

            constraints.append({
                "question_id": "max_weight_g",
                "field": "weight_g",
                "label": f"Weight <= {max_w:g} g",
                "relax_hint": f"Allow mice heavier than {max_w:g} g",
                "eval_fn": eval_max_weight,
            })

    elif category_id == "keyboards":
        if mandatory_flags.get("switch_pref", False) and answers.get("switch_pref") in ("mechanical", "quiet"):
            wanted = str(answers["switch_pref"])

            def eval_switch(product: Dict[str, Any], price_info: Dict[str, Any], sw_pref=wanted) -> Tuple[str, Optional[str]]:
                _ = price_info
                if get_field_state(product, "switch_type") != "present":
                    return "unknown", "Switch type is unconfirmed"
                sw = str(get_spec_or_eval(product, "switch_type") or "").lower()
                is_mech = any(tok in sw for tok in ("mechanical", "optical", "hall", "topre"))
                if sw_pref == "mechanical":
                    return ("pass", None) if is_mech else ("fail", f"Uses {get_spec_or_eval(product, 'switch_type')} switches")
                is_quiet = any(tok in sw for tok in ("scissor", "membrane", "chiclet", "silent"))
                return ("pass", None) if is_quiet else ("fail", f"Uses {get_spec_or_eval(product, 'switch_type')} switches")

            constraints.append({
                "question_id": "switch_pref",
                "field": "switch_type",
                "label": f"{wanted.title()} switch preference",
                "relax_hint": "Include other switch technologies",
                "eval_fn": eval_switch,
            })

    elif category_id == "gaming":
        if answers.get("accessory_type") and mandatory_flags.get("accessory_type", True):
            wanted_type = str(answers["accessory_type"]).strip().lower()

            def eval_acc_type(product: Dict[str, Any], price_info: Dict[str, Any], wt=wanted_type) -> Tuple[str, Optional[str]]:
                _ = price_info
                if get_field_state(product, "accessory_type") != "present":
                    return "unknown", "Accessory type is unconfirmed"
                raw_t = str(get_spec_or_eval(product, "accessory_type") or "").lower()
                if wt in ("controller", "gamepad"):
                    ok = any(tok in raw_t for tok in ("gamepad", "controller"))
                    return ("pass", None) if ok else ("fail", f"Accessory is {get_spec_or_eval(product, 'accessory_type')}, not a controller")
                return ("pass", None) if wt in raw_t else ("fail", f"Accessory is {get_spec_or_eval(product, 'accessory_type')}")

            constraints.append({
                "question_id": "accessory_type",
                "field": "accessory_type",
                "label": f"Gear type: {answers['accessory_type']}",
                "relax_hint": "Include other gaming accessory types",
                "eval_fn": eval_acc_type,
            })

        if answers.get("platform") and mandatory_flags.get("platform", True):
            target_plat = str(answers["platform"]).strip()

            def eval_platform(product: Dict[str, Any], price_info: Dict[str, Any], tp=target_plat) -> Tuple[str, Optional[str]]:
                _ = price_info
                if get_field_state(product, "platform") != "present":
                    return "unknown", f"Platform compatibility with {tp} is unconfirmed"
                plat_val = str(get_spec_or_eval(product, "platform") or "")
                matched = gaming_platform_matches(plat_val, tp)
                if matched is True:
                    return "pass", None
                if matched is False:
                    return "fail", f"Supports {plat_val} (not {tp})"
                return "unknown", f"Platform compatibility with {tp} is unconfirmed"

            constraints.append({
                "question_id": "platform",
                "field": "platform",
                "label": f"Compatible with {target_plat}",
                "relax_hint": "Include accessories for other platforms",
                "eval_fn": eval_platform,
            })

    return constraints


def evaluate_constraints(
    products: List[Dict[str, Any]],
    price_map: Dict[str, Dict[str, Any]],
    constraints: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Evaluate all constraints deterministically across candidates without hidden exceptions.
    """
    passed_products: List[Dict[str, Any]] = []
    near_matches: List[Dict[str, Any]] = []
    per_constraint_passes: List[List[bool]] = [[] for _ in constraints]

    for p in products:
        pid = p["id"]
        price_info = price_map[pid]
        gaps: List[str] = []
        unknown_gaps: List[str] = []
        all_ok = True

        for idx, c in enumerate(constraints):
            status, msg = c["eval_fn"](p, price_info)
            is_ok = status == "pass"
            per_constraint_passes[idx].append(is_ok)
            if not is_ok:
                all_ok = False
                if msg:
                    gaps.append(msg)
                    if status == "unknown":
                        unknown_gaps.append(msg)

        if all_ok:
            passed_products.append(p)
        else:
            near_matches.append({
                "product": p,
                "gaps": gaps,
                "unknown_gaps": unknown_gaps,
                "gap_count": len(gaps),
                "price_info": price_info,
            })

    return {
        "passed_products": passed_products,
        "near_matches": near_matches,
        "per_constraint_passes": per_constraint_passes,
    }
