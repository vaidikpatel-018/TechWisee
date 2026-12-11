"""
TechWisee Side-by-Side Comparison Engine.
Compares two products in the same category across category-specific dimensions,
highlights meaningful differences without blindly declaring a single universal winner,
translates recorded drawbacks into plain buyer impact, and builds a practical verdict
grounded strictly in recorded catalogue data.
"""

import re
from typing import Any, Dict, List, Optional, Tuple
from backend.categories.registry import CATEGORIES
from backend.data.compat import get_field_state, get_spec_or_eval
from backend.repositories import ProductRepository, RepositoryContainer, resolve_repositories
from backend.utils import format_inr


def _is_missing(val: Any) -> bool:
    """Return True when a specification value is missing or blank."""
    return val is None or (isinstance(val, str) and not val.strip())


def _is_wired_only_headphone(product: Dict[str, Any]) -> bool:
    """Return True when a headphone is strictly wired with no wireless mode."""
    if product.get("category") != "headphones":
        return False
    caps = product.get("capabilities") or {}
    if "is_wired" in caps or "is_wireless" in caps:
        return bool(caps.get("is_wired")) and not bool(caps.get("is_wireless"))
    specs = product.get("specs") or {}
    return bool(specs.get("is_wired")) and not bool(specs.get("is_wireless"))


def _is_ac_powered_speaker(product: Dict[str, Any]) -> bool:
    """Return True when a speaker runs on AC power without an internal battery."""
    if product.get("category") != "speakers":
        return False
    caps = product.get("capabilities") or {}
    if "is_battery_powered" in caps:
        return caps.get("is_battery_powered") is False
    specs = product.get("specs") or {}
    speaker_type = str(specs.get("speaker_type") or "").lower()
    return (specs.get("battery_hours") == 0 or specs.get("battery_hours") is None) and "portable" not in speaker_type


def _has_inapplicable_microphone(product: Dict[str, Any], raw_val: Any = None) -> bool:
    """Return True when a wired headphone lacks a built-in microphone."""
    if product.get("category") != "headphones":
        return False
    caps = product.get("capabilities") or {}
    if caps.get("has_microphone") is False:
        return True
    return _is_wired_only_headphone(product) and (raw_val is None or raw_val == 0)


def _is_not_applicable_field(product: Dict[str, Any], key: str, raw_val: Any = None) -> bool:
    """Identify capability-inapplicable specs and legacy sentinels that must not be compared as numeric quantities."""
    if get_field_state(product, key) == "not_applicable":
        return True
    if _is_wired_only_headphone(product) and key == "battery_hours" and (raw_val is None or raw_val == 99):
        return True
    if _is_wired_only_headphone(product) and key == "mic_score" and (raw_val is None or raw_val == 0):
        return True
    if _is_ac_powered_speaker(product) and key == "battery_hours" and (raw_val is None or raw_val == 0):
        return True
    return False


def _format_value(
    val: Any,
    field: Dict[str, Any],
    product: Optional[Dict[str, Any]] = None,
) -> str:
    """Format a specification value cleanly for everyday buyers, handling capability states and missing data."""
    key = field.get("key", "")
    cat = product.get("category") if product else None

    if product and _is_wired_only_headphone(product):
        if key == "battery_hours" and (val is None or val == 99):
            return "Wired — no battery required"
        if key == "mic_score" and _has_inapplicable_microphone(product, val):
            return "None (wired audio only)"

    if product and _is_ac_powered_speaker(product) and key == "battery_hours" and (val is None or val == 0):
        return "AC powered — no internal battery"

    if key == "price" and product and product.get("is_preview_only"):
        parts = []
        price_type = product.get("price_type")
        if not _is_missing(val) and price_type != "MRP":
            conditional = product.get("price_conditionality") not in (None, "unconditional")
            label = "Conditional offer" if conditional else "Observed selling price"
            parts.append(f"{label} {format_inr(val)}")
        else:
            parts.append("Selling price unavailable")
        if product.get("price_observation_date"):
            parts.append(f"Recorded {product['price_observation_date']}")
        if product.get("mrp_inr") is not None:
            mrp = f"Manufacturer MRP {format_inr(product['mrp_inr'])}"
            if price_type == "MRP":
                parts.insert(0, mrp)
            else:
                parts.append(mrp)
        parts.append("Current price and availability unverified")
        return " · ".join(parts)

    if _is_missing(val):
        return "Price unavailable" if key == "price" else "Not specified"

    if cat == "monitors" and key == "usbc_pd_watts" and val == 0:
        return "Not supported"
    if cat == "cameras" and key == "ibis_stops" and val == 0:
        return "Not equipped"
    if cat == "televisions" and key == "hdmi_21_ports" and val == 0:
        return "None"

    if isinstance(val, bool):
        if key == "is_upgradeable":
            return "User-upgradeable" if val else "Fixed (non-upgradeable)"
        return "Yes" if val else "No"

    if field.get("format") == "currency":
        if product and product.get("is_demo") is False:
            ptype = product.get("price_type")
            if ptype == "MRP":
                return f"{format_inr(val)} (MRP)"
            if ptype == "current_offer":
                return f"{format_inr(val)} (Observed offer)"
        return format_inr(val)

    if key == "storage_gb" and isinstance(val, (int, float)) and val >= 1024:
        tb = val / 1024
        txt = f"{int(tb)}" if tb % 1 == 0 else f"{tb:.1f}"
        return f"{txt} TB"

    unit = field.get("unit", "")
    if isinstance(val, float):
        txt = f"{int(val)}" if val % 1 == 0 else f"{val:g}"
    else:
        txt = str(val)

    if not unit:
        return txt
    if unit == '"':
        return f'{txt}"'
    if unit == "/10":
        return f"{txt} / 10"
    if unit == "%":
        return f"{txt}%"
    return f"{txt} {unit}"


def _resolve_numeric(product: Dict[str, Any], field: Dict[str, Any]) -> Optional[float]:
    """Resolve comparable numeric value for a field, returning None on inapplicable or missing specs."""
    key = field.get("score_key") or field["key"]
    raw_field_val = product.get("price") if field["key"] == "price" else get_spec_or_eval(product, field["key"])
    if _is_missing(raw_field_val) or _is_not_applicable_field(product, field["key"], raw_field_val):
        return None
    if key == "price":
        price = product.get("price")
        return float(price) if isinstance(price, (int, float)) and price > 0 else None
    val = get_spec_or_eval(product, key)
    if isinstance(val, bool):
        return 1.0 if val else 0.0
    if isinstance(val, (int, float)):
        return float(val)
    return None


_PRESERVE_UPPER = {"RAM", "SSD", "GPU", "CPU", "USB-C", "USB", "XLR", "PD", "HDMI", "HDR", "OLED", "QLED", "DCI-P3", "IPS", "VA", "SoC", "ANC", "IBIS", "FPS"}


def _humanize_label(label: str) -> str:
    """Lowercase label words while preserving technical acronyms and proper nouns."""
    words = []
    for i, w in enumerate(label.split()):
        core = w.strip("()/,")
        if core in _PRESERVE_UPPER or core.startswith("HDMI") or core.startswith("USB-C"):
            words.append(w)
        elif "-" in w:
            parts = [p if p in _PRESERVE_UPPER else p.lower() for p in w.split("-")]
            words.append("-".join(parts))
        elif i == 0:
            words.append(w.lower())
        else:
            words.append(w.lower())
    return " ".join(words)


def _lower_first(text: str) -> str:
    if not text:
        return ""
    if len(text) > 1 and text[:2].isupper():
        return text
    return text[0].lower() + text[1:]


def _fmt_num(val: Any) -> str:
    if isinstance(val, float):
        return f"{int(val)}" if val % 1 == 0 else f"{val:g}"
    return str(val)


def _join_clauses(items: List[str]) -> str:
    items = [i for i in items if i]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return f"{', '.join(items[:-1])}, and {items[-1]}"


# Translates recorded technical caveats into everyday buyer impact without inferring unsupported flaws.
_CAVEAT_IMPACT_RULES: List[Tuple[Optional[Tuple[str, ...]], str, str]] = [
    (
        None,
        r"srgb|color gamut|colour gamut|muted color",
        "Colors may look less accurate or less vibrant than wide-gamut screens, especially for photo editing or design work.",
    ),
    (
        None,
        r"modest unplugged battery|shorter 6-hour battery|battery.*trails|4,000 mAh cell is modest",
        "You may need to keep a charger handy and plug in more often when using it away from a power outlet.",
    ),
    (
        None,
        r"fans?\b.*(audible|loud)|loud fans|noisier than",
        "Cooling fans or moving parts can become noticeably audible during demanding workloads.",
    ),
    (
        ("laptops", "keyboards", "smartphones", "tablets"),
        r"soldered|non-upgradeable|cannot be upgraded",
        "Memory or storage cannot be expanded later, so choose enough capacity up front.",
    ),
    (
        ("laptops", "monitors", "televisions", "tablets"),
        r"glossy screen|reflect",
        "The screen can catch glare when seated near bright windows or overhead lighting.",
    ),
    (
        ("monitors",),
        r"no usb-c power delivery|no usb-c pd|won't charge laptops|no usb-c laptop charging",
        "Will not power or charge a laptop over a single USB-C cable, so you still need your laptop charger.",
    ),
    (
        ("laptops", "monitors", "smartphones", "mice", "tablets"),
        r"integrated graphics only|integrated gpu limits|not suited for heavy.*gaming|not aimed at fast-twitch|not meant for heavy 3d|not intended for heavy 3d|not for gaming",
        "Better suited to everyday work rather than heavy 3D gaming or demanding graphics tasks.",
    ),
    (
        ("laptops", "smartphones", "televisions", "monitors", "tablets"),
        r"\b60hz\b",
        "Standard 60 Hz refresh rate means scrolling and fast motion look less fluid than 120 Hz+ screens.",
    ),
    (
        ("laptops", "keyboards"),
        r"heavy\b.*(kg|g)|build plus power brick|desk anchor",
        "Noticeably heavier to carry in a bag regularly, making it better suited to a dedicated desk setup.",
    ),
    (
        ("cameras",),
        r"adds bag weight|heavier .*body",
        "Heavier camera kit weight can feel tiring during long all-day handheld shoots.",
    ),
    (
        ("headphones", "keyboards", "mice", "speakers", "gaming"),
        r"no bluetooth|wired only|no wireless|attached straight cable",
        "Uses a wired connection only, without wireless freedom or Bluetooth pairing.",
    ),
    (
        ("headphones",),
        r"open-back design leaks",
        "Open-back earcups let sound leak in and out, so they are meant for quiet rooms rather than commutes.",
    ),
    (
        ("microphones",),
        r"xlr audio interface|48v phantom power",
        "Requires an external XLR audio interface rather than plugging directly into a computer USB port.",
    ),
    (
        ("smartphones",),
        r"no optical telephoto|no telephoto|no dedicated optical telephoto",
        "Relies on digital cropping rather than an optical zoom lens for distant subjects.",
    ),
    (
        ("cameras",),
        r"lacks in-body stabilization|no .*ibis|electronic stabilization",
        "Without built-in sensor stabilization, handheld shots in low light or video benefit from stabilized lenses or a tripod.",
    ),
    (
        ("headphones", "speakers", "tablets", "monitors"),
        r"requires apple devices|shines best on ios",
        "Full smart features work best within Apple's ecosystem and are more limited on Android or Windows.",
    ),
    (
        None,
        r"not officially sold.*india|importer|import \+ customs",
        "Requires importing in India, which affects local pricing and official warranty support.",
    ),
    (
        ("televisions", "monitors"),
        r"less punchy.*sunlit|viewing angles soften|narrower off-axis",
        "Picture brightness and contrast look best when seated directly in front of the screen indoors.",
    ),
    (
        None,
        r"dongle required|no headphone jack|no 3\.5mm|usb 2\.0 port",
        "Built-in port selection is limited, so check whether you need adapters or dongles for existing accessories.",
    ),
    (
        ("smartphones",),
        r"18w wired charging|25w charging|slower wired charging",
        "Recharging takes longer than faster-charging rivals, especially when topping up in a hurry.",
    ),
    (
        None,
        r"cost extra|sold separately",
        "Key accessories (such as styluses, stands, paddles, or keyboards) are sold separately.",
    ),
]


def _translate_caveat(raw_caveat: str, category_id: str) -> Optional[str]:
    """Convert a single recorded caveat into a concise practical impact note for everyday buyers."""
    cleaned = str(raw_caveat or "").strip().rstrip(".")
    if not cleaned:
        return None
    if re.search(r"^(higher upfront price|premium.*price|high flagship price|flagship luxury pricing|premium price)", cleaned, re.I):
        return None
    for cats, pattern, friendly in _CAVEAT_IMPACT_RULES:
        if cats is not None and category_id not in cats:
            continue
        if re.search(pattern, cleaned, re.I):
            return friendly
    return f"{cleaned}."


def _build_practical_drawbacks(product: Dict[str, Any]) -> List[str]:
    """Return up to 2 concise plain-language practical caveats grounded strictly in catalog caveats."""
    category_id = product.get("category", "")
    notes: List[str] = []
    seen = set()
    for raw in product.get("caveats") or []:
        translated = _translate_caveat(raw, category_id)
        if translated and translated not in seen:
            seen.add(translated)
            notes.append(translated)
        if len(notes) >= 2:
            break
    return notes


def _compare_numeric_metric(
    prod_a: Dict[str, Any],
    prod_b: Dict[str, Any],
    key: str,
    threshold: float = 0.4,
) -> Optional[str]:
    """Return 'a', 'b', 'tie', or None if metric missing on either product."""
    va = get_spec_or_eval(prod_a, key)
    vb = get_spec_or_eval(prod_b, key)
    if not isinstance(va, (int, float)) or not isinstance(vb, (int, float)):
        return None
    if abs(float(va) - float(vb)) < threshold:
        return "tie"
    return "a" if float(va) > float(vb) else "b"


def _performance_summary(category_id: str, prod_a: Dict[str, Any], prod_b: Dict[str, Any]) -> str:
    sa = prod_a.get("specs") or {}
    sb = prod_b.get("specs") or {}
    na, nb = prod_a["model"], prod_b["model"]

    if category_id == "laptops":
        gpu_cmp = _compare_numeric_metric(prod_a, prod_b, "gpu_score", 1.2)
        cpu_cmp = _compare_numeric_metric(prod_a, prod_b, "cpu_score", 0.5)
        if gpu_cmp in ("a", "b"):
            lead = prod_a if gpu_cmp == "a" else prod_b
            ls = lead.get("specs") or {}
            return (
                f"{lead['model']} is stronger for gaming, 3D rendering, and graphics work thanks to its "
                f"{ls.get('gpu_label', 'stronger GPU')}."
            )
        if cpu_cmp in ("a", "b"):
            lead = prod_a if cpu_cmp == "a" else prod_b
            ls = lead.get("specs") or {}
            return f"{lead['model']} pulls ahead on processing speed with {ls.get('cpu_label', 'a faster CPU')}."
        if cpu_cmp == "tie":
            return f"Both {na} and {nb} deliver closely matched everyday processing performance."
        return "Insufficient processor and graphics benchmark data to separate performance cleanly."

    if category_id in ("smartphones", "tablets"):
        cmp_res = _compare_numeric_metric(prod_a, prod_b, "perf_score", 0.5)
        if cmp_res == "a":
            return f"{na} offers faster app and gaming performance ({sa.get('chipset', 'higher chip tier')})."
        if cmp_res == "b":
            return f"{nb} offers faster app and gaming performance ({sb.get('chipset', 'higher chip tier')})."
        if cmp_res == "tie":
            return f"App and everyday chip performance is very similar between {na} and {nb}."
        return "Insufficient processor data in the catalogue to compare performance."

    if category_id == "televisions":
        g_cmp = _compare_numeric_metric(prod_a, prod_b, "gaming_score", 0.8)
        c_cmp = _compare_numeric_metric(prod_a, prod_b, "contrast_score", 0.8)
        if g_cmp in ("a", "b"):
            lead = prod_a if g_cmp == "a" else prod_b
            return f"{lead['model']} handles fast 120Hz+ console gaming and motion better ({lead['specs'].get('refresh_hz')} Hz)."
        if c_cmp in ("a", "b"):
            lead = prod_a if c_cmp == "a" else prod_b
            return f"{lead['model']} delivers stronger movie contrast and black levels ({lead['specs'].get('panel_type')})."
        return f"{na} and {nb} offer comparable picture processing at their tiers."

    if category_id == "monitors":
        ra, rb = sa.get("refresh_hz"), sb.get("refresh_hz")
        if isinstance(ra, (int, float)) and isinstance(rb, (int, float)) and abs(ra - rb) >= 40:
            fast = prod_a if ra > rb else prod_b
            slow = prod_b if ra > rb else prod_a
            return (
                f"{fast['model']} is much smoother for fast motion and gaming ({fast['specs'].get('refresh_hz')} Hz vs "
                f"{slow['specs'].get('refresh_hz')} Hz)."
            )
        color_cmp = _compare_numeric_metric(prod_a, prod_b, "color_gamut_pct", 4.0)
        if color_cmp in ("a", "b"):
            lead = prod_a if color_cmp == "a" else prod_b
            return f"{lead['model']} covers a wider color range for editing ({lead['specs'].get('color_gamut_pct')}% DCI-P3)."
        return f"Display responsiveness and clarity are evenly matched between {na} and {nb}."

    metric_map = {
        "cameras": ("autofocus_score", "autofocus and capture responsiveness"),
        "headphones": ("sound_score", "overall sound clarity and detail"),
        "microphones": ("voice_clarity_score", "vocal clarity"),
        "keyboards": ("gaming_latency_score", "gaming response speed"),
        "mice": ("sensor_score", "sensor precision and tracking"),
        "speakers": ("watts_rms", "room-filling output power"),
        "gaming": ("precision_score", "input precision and control"),
    }
    key, desc = metric_map.get(category_id, ("", "core performance"))
    threshold = 10.0 if key == "watts_rms" else 0.5
    cmp_res = _compare_numeric_metric(prod_a, prod_b, key, threshold) if key else None
    if cmp_res == "a":
        return f"{na} leads in {desc}."
    if cmp_res == "b":
        return f"{nb} leads in {desc}."
    if cmp_res == "tie":
        return f"{desc[0].upper() + desc[1:]} is closely matched between {na} and {nb}."
    return "Insufficient performance data in the catalogue to separate these models."


def _value_summary(
    prod_a: Dict[str, Any],
    prod_b: Dict[str, Any],
    a_wins: List[str],
    b_wins: List[str],
) -> str:
    if prod_a.get("is_preview_only") or prod_b.get("is_preview_only"):
        return "Compare the recorded prices below. Current price and availability are unverified."
    pa, pb = prod_a.get("price"), prod_b.get("price")
    if not isinstance(pa, (int, float)) or not isinstance(pb, (int, float)) or pa <= 0 or pb <= 0:
        return "Sample pricing is incomplete for one or both models, so value cannot be compared reliably."

    diff = abs(pa - pb)
    max_p = max(pa, pb)
    if diff <= max(1500, int(max_p * 0.04)):
        return f"Both sit in a similar price bracket ({format_inr(pa)} vs {format_inr(pb)}), so base your choice on features."

    cheaper = prod_a if pa < pb else prod_b
    pricier = prod_b if cheaper["id"] == prod_a["id"] else prod_a
    cheaper_wins = [w for w in (a_wins if cheaper["id"] == prod_a["id"] else b_wins)]
    pricier_wins = [w for w in (b_wins if cheaper["id"] == prod_a["id"] else a_wins)]

    savings = format_inr(diff)
    if len(cheaper_wins) >= len(pricier_wins):
        win_count = len(cheaper_wins)
        win_phrase = (
            f"{win_count} key spec{'s' if win_count != 1 else ''}"
            if win_count > 0
            else "core specifications"
        )
        return (
            f"{cheaper['model']} offers stronger everyday value—saving {savings} while staying competitive "
            f"or ahead on {win_phrase}."
        )
    trade_str = _join_clauses([_humanize_label(w) for w in pricier_wins[:2]])
    return (
        f"{cheaper['model']} gives better upfront value by saving {savings}; "
        f"{pricier['model']} costs more primarily for {trade_str or 'higher-tier specifications'}."
    )


def _portability_or_fit_summary(
    category_id: str,
    prod_a: Dict[str, Any],
    prod_b: Dict[str, Any],
) -> Tuple[str, str]:
    """Return (section_label, summary_text) grounded strictly in real weight/battery/fit data."""
    sa = prod_a.get("specs") or {}
    sb = prod_b.get("specs") or {}
    na, nb = prod_a["model"], prod_b["model"]

    if category_id == "laptops":
        wa, wb = sa.get("weight_kg"), sb.get("weight_kg")
        ba, bb = sa.get("battery_hours"), sb.get("battery_hours")
        notes: List[str] = []
        if isinstance(wa, (int, float)) and isinstance(wb, (int, float)) and abs(wa - wb) >= 0.15:
            lighter = prod_a if wa < wb else prod_b
            heavier = prod_b if wa < wb else prod_a
            notes.append(f"{lighter['model']} is lighter to carry ({_fmt_num(lighter['specs']['weight_kg'])} kg vs {_fmt_num(heavier['specs']['weight_kg'])} kg)")
        if isinstance(ba, (int, float)) and isinstance(bb, (int, float)) and abs(ba - bb) >= 2:
            longer = prod_a if ba > bb else prod_b
            shorter = prod_b if ba > bb else prod_a
            notes.append(f"{longer['model']} lasts longer unplugged (~{_fmt_num(longer['specs']['battery_hours'])} hrs vs ~{_fmt_num(shorter['specs']['battery_hours'])} hrs est.)")
        if notes:
            joined = "; ".join(notes)
            return "Portability & Battery", f"{joined[0].upper()}{joined[1:]}."
        return "Portability & Battery", f"Both {na} and {nb} have similar travel weight and estimated unplugged battery life."

    if category_id == "tablets":
        wa, wb = sa.get("weight_g"), sb.get("weight_g")
        if isinstance(wa, (int, float)) and isinstance(wb, (int, float)) and abs(wa - wb) >= 60:
            lighter = prod_a if wa < wb else prod_b
            return "Portability & Endurance", f"{lighter['model']} is easier to hold for long reading sessions ({lighter['specs']['weight_g']} g vs {(prod_b if wa < wb else prod_a)['specs']['weight_g']} g)."
        return "Portability & Endurance", "Similar handheld weight and battery endurance."

    if category_id in ("smartphones", "cameras", "mice"):
        wa, wb = sa.get("weight_g"), sb.get("weight_g")
        if isinstance(wa, (int, float)) and isinstance(wb, (int, float)) and abs(wa - wb) >= (12 if category_id == "mice" else 20):
            lighter = prod_a if wa < wb else prod_b
            heavier = prod_b if wa < wb else prod_a
            return "Portability & Handling", f"{lighter['model']} feels lighter in hand or pocket ({int(lighter['specs']['weight_g'])} g vs {int(heavier['specs']['weight_g'])} g)."
        return "Portability & Handling", f"Similar physical weight between {na} and {nb}."

    if category_id == "headphones":
        wa, wb = _is_wired_only_headphone(prod_a), _is_wired_only_headphone(prod_b)
        if wa != wb:
            wireless = prod_b if wa else prod_a
            wired = prod_a if wa else prod_b
            return "Commute & Flexibility", f"{wireless['model']} offers cable-free travel and active use, while {wired['model']} is strictly wired for desk or studio listening."
        anc_cmp = _compare_numeric_metric(prod_a, prod_b, "anc_score", 1.0)
        if anc_cmp in ("a", "b"):
            lead = prod_a if anc_cmp == "a" else prod_b
            return "Commute & Isolation", f"{lead['model']} blocks noticeably more background noise for flights and noisy commutes."
        return "Commute & Comfort", f"Comparable travel fit and comfort across {na} and {nb}."

    if category_id == "speakers":
        aa, ab = _is_ac_powered_speaker(prod_a), _is_ac_powered_speaker(prod_b)
        if aa != ab:
            portable = prod_b if aa else prod_a
            ac = prod_a if aa else prod_b
            return "Portability & Power", f"{portable['model']} runs on battery for outdoor carry ({portable['specs'].get('battery_hours')} hrs), whereas {ac['model']} stays plugged into wall power."
        if aa and ab:
            return "Setup & Placement", "Both require AC wall power and are designed for stationary desk or living-room placement."
        return "Portability & Battery", f"Both are battery-powered portable speakers suited to on-the-go listening."

    if category_id == "monitors":
        pda, pdb = sa.get("usbc_pd_watts") or 0, sb.get("usbc_pd_watts") or 0
        if (pda > 0) != (pdb > 0):
            dock = prod_a if pda > pdb else prod_b
            return "Desk Connectivity", f"{dock['model']} supports single-cable USB-C laptop charging ({dock['specs']['usbc_pd_watts']} W), keeping desks cleaner."
        return "Desk & Ergonomics", "Compare screen sizes and port options below to match your desk depth."

    if category_id == "televisions":
        bright = _compare_numeric_metric(prod_a, prod_b, "brightness_score", 0.8)
        if bright in ("a", "b"):
            lead = prod_a if bright == "a" else prod_b
            return "Room Lighting Fit", f"{lead['model']} stays brighter in sunlit living rooms, while OLED panels shine brightest in dimmer rooms."
        return "Room Lighting Fit", "Both perform well in typical mixed living-room lighting."

    return "Practical Fit", "Check connectivity, compatibility, and sizing in the comparison table below for your setup."


def _buyer_guidance(
    prod: Dict[str, Any],
    other: Dict[str, Any],
    own_wins: List[str],
    category_id: str,
) -> str:
    """Summarize what kind of buyer each product fits best, strictly from recorded facts."""
    reasons: List[str] = []
    if (
        not (prod.get("is_preview_only") or other.get("is_preview_only"))
        and prod.get("price") and other.get("price")
        and prod["price"] < other["price"] - max(1500, int(other["price"] * 0.04))
    ):
        reasons.append(f"lower cost (saves {format_inr(other['price'] - prod['price'])})")

    for win in own_wins[:3]:
        reasons.append(_humanize_label(win))

    specs = prod.get("specs") or {}
    if not reasons:
        if category_id == "laptops" and specs.get("is_quiet"):
            reasons.append("quiet or fanless everyday use")
        elif category_id == "headphones" and _is_wired_only_headphone(prod):
            reasons.append("zero-latency wired studio listening")
        elif category_id == "speakers" and _is_ac_powered_speaker(prod):
            reasons.append("stationary desk or living-room listening on AC power")
        elif prod.get("highlights"):
            reasons.append(_lower_first(str(prod["highlights"][0]).rstrip(".")))

    if not reasons:
        return f"{prod['model']}: Balanced option if its specific form factor or brand ecosystem suits you better."
    return f"{prod['model']}: Better for buyers prioritizing {_join_clauses(reasons[:3])}."


def _build_buying_verdict(
    category_id: str,
    prod_a: Dict[str, Any],
    prod_b: Dict[str, Any],
    rows: List[Dict[str, Any]],
    a_wins: List[str],
    b_wins: List[str],
    answers: Dict[str, Any],
) -> Dict[str, Any]:
    usable_spec_rows = sum(1 for r in rows if r["key"] != "price" and r["value_a"] != "Not specified" and r["value_b"] != "Not specified")
    diff_rows = [r for r in rows if r["meaningful_diff"]]

    if usable_spec_rows < 2:
        insufficient_msg = (
            "There is not enough shared catalogue specification data between these two models to give a reliable comparison verdict."
        )
        return {
            "headline": "Insufficient catalogue data to compare reliably",
            "summary": insufficient_msg,
            "tailored_to_user": bool(answers),
            "insufficient_info": insufficient_msg,
            "highlights": {
                "performance": "Insufficient recorded performance data to separate these products.",
                "value": _value_summary(prod_a, prod_b, a_wins, b_wins),
                "portability_label": "Portability & Practical Fit",
                "portability": "Insufficient specification coverage to judge portability or daily fit.",
            },
            "choose_a": f"{prod_a['model']}: Check individual product specifications before deciding.",
            "choose_b": f"{prod_b['model']}: Check individual product specifications before deciding.",
        }

    perf_note = _performance_summary(category_id, prod_a, prod_b)
    value_note = _value_summary(prod_a, prod_b, a_wins, b_wins)
    port_label, port_note = _portability_or_fit_summary(category_id, prod_a, prod_b)
    choose_a = _buyer_guidance(prod_a, prod_b, a_wins, category_id)
    choose_b = _buyer_guidance(prod_b, prod_a, b_wins, category_id)

    usage = answers.get("usage", "")
    priority = answers.get("priority", "")
    price_a, price_b = prod_a.get("price"), prod_b.get("price")
    both_priced = (
        not (prod_a.get("is_preview_only") or prod_b.get("is_preview_only"))
        and price_a is not None and price_b is not None and price_a > 0 and price_b > 0
    )
    price_diff = abs(price_a - price_b) if both_priced else None

    a_non_price = [w for w in a_wins if w != "Sample Price"]
    b_non_price = [w for w in b_wins if w != "Sample Price"]

    if len(diff_rows) == 0:
        headline = f"{prod_a['model']} and {prod_b['model']} are closely matched across shared specs"
        summary = "Because key specifications match closely, choose based on price, preferred design, or brand ecosystem."
    elif priority == "value" and price_diff is not None and price_diff >= 2500:
        cheaper = prod_a if price_a <= price_b else prod_b
        headline = f"Value edge to {cheaper['model']} — each model serves a different priority"
        summary = f"Based on your value priority, {cheaper['model']} saves {format_inr(price_diff)}, while the alternative justifies its higher cost only where you specifically need its spec advantages."
    elif priority == "portability" and category_id in ("laptops", "tablets", "smartphones", "cameras", "mice"):
        wt_key = "weight_kg" if category_id == "laptops" else "weight_g"
        wa, wb = (prod_a.get("specs") or {}).get(wt_key), (prod_b.get("specs") or {}).get(wt_key)
        if isinstance(wa, (int, float)) and isinstance(wb, (int, float)) and wa != wb:
            lighter = prod_a if wa < wb else prod_b
            headline = f"Portability edge to {lighter['model']} — compare trade-offs by priority"
            summary = f"With your portability focus, {lighter['model']} is lighter to carry; review whether its screen or performance trade-offs fit your daily work."
        else:
            headline = f"Choose by priority: {prod_a['model']} vs {prod_b['model']}"
            summary = "Both carry similar weight, so look closely at battery life, performance, and sample price below."
    elif usage == "gaming" or priority == "performance":
        headline = f"Choose by performance focus vs everyday trade-offs"
        summary = f"{perf_note} Compare that against price, portability, and the practical notes below before picking."
    if a_non_price and b_non_price:
        headline = f"No single universal winner — {prod_a['model']} vs {prod_b['model']}"
        summary = (
            f"{prod_a['model']} leads on {_join_clauses([_humanize_label(w) for w in a_non_price[:2]])}, "
            f"while {prod_b['model']} counters on {_join_clauses([_humanize_label(w) for w in b_non_price[:2]])}."
        )
    else:
        headline = f"Different strengths: {prod_a['model']} vs {prod_b['model']}"
        summary = f"{perf_note} {value_note}"

    return {
        "headline": headline,
        "summary": summary,
        "tailored_to_user": bool(answers),
        "insufficient_info": None,
        "highlights": {
            "performance": perf_note,
            "value": value_note,
            "portability_label": port_label,
            "portability": port_note,
        },
        "choose_a": choose_a,
        "choose_b": choose_b,
    }


def compare_products(
    product_a_id: str,
    product_b_id: str,
    user_answers: Optional[Dict[str, Any]] = None,
    *,
    product_repo: Optional[ProductRepository] = None,
    repositories: Optional[RepositoryContainer] = None,
) -> Dict[str, Any]:
    repos = resolve_repositories(repositories, product_repo=product_repo)
    fetched = repos.products.get_by_ids([product_a_id, product_b_id])
    prod_a = fetched.get(product_a_id)
    prod_b = fetched.get(product_b_id)
    if not prod_a or not prod_b:
        raise ValueError("One or both product IDs were not found.")
    for prod in (prod_a, prod_b):
        if (
            prod.get("is_demo") is False
            and not prod.get("is_preview_only")
            and isinstance(prod.get("publication"), dict)
        ):
            caps = prod["publication"].get("capabilities") or {}
            if not caps or caps.get("specification_comparison") is not True:
                raise ValueError("One or both products are not cleared for specification comparison.")
    if prod_a["category"] != prod_b["category"]:
        raise ValueError("Side-by-side comparison requires two products from the same category.")

    category_id = prod_a["category"]
    cat = CATEGORIES[category_id]
    answers = user_answers or {}

    rows: List[Dict[str, Any]] = []
    a_wins: List[str] = []
    b_wins: List[str] = []
    key_differences: List[str] = []

    for field in cat["comparison_fields"]:
        key = field["key"]
        raw_a = prod_a.get("price") if key == "price" else get_spec_or_eval(prod_a, key)
        raw_b = prod_b.get("price") if key == "price" else get_spec_or_eval(prod_b, key)

        na_a = key != "price" and _is_not_applicable_field(prod_a, key, raw_a)
        na_b = key != "price" and _is_not_applicable_field(prod_b, key, raw_b)

        # Keep the price row visible even when neither product has a price.
        if key != "price" and _is_missing(raw_a) and _is_missing(raw_b) and not na_a and not na_b:
            continue

        disp_a = _format_value(raw_a, field, prod_a)
        disp_b = _format_value(raw_b, field, prod_b)

        num_a = _resolve_numeric(prod_a, field)
        num_b = _resolve_numeric(prod_b, field)
        if key == "price" and (prod_a.get("is_demo") is False or prod_b.get("is_demo") is False):
            if prod_a.get("is_preview_only") or prod_b.get("is_preview_only") or prod_a.get("price_type") != prod_b.get("price_type"):
                num_a = None
                num_b = None
        better_rule = field.get("better", "context")

        if better_rule == "context_lower":
            effective_rule = "lower" if answers.get("priority") != "performance" else "context"
        elif better_rule == "context_higher":
            effective_rule = "context"
        else:
            effective_rule = better_rule

        winner = "tie"
        meaningful_diff = False

        # For Call / Mic Clarity, an equipped working mic wins over an inapplicable absent mic
        if key == "mic_score" and na_a != na_b:
            meaningful_diff = True
            if na_a and isinstance(num_b, (int, float)) and num_b > 0:
                winner = "b"
            elif na_b and isinstance(num_a, (int, float)) and num_a > 0:
                winner = "a"
        elif num_a is not None and num_b is not None and effective_rule in ("higher", "lower"):
            if isinstance(raw_a, bool) and isinstance(raw_b, bool):
                if raw_a != raw_b:
                    meaningful_diff = True
                    winner_is_a = raw_a if effective_rule == "higher" else not raw_a
                    winner = "a" if winner_is_a else "b"
            else:
                spread = abs(num_a - num_b)
                scale = max(abs(num_a), abs(num_b), 1.0)
                if spread / scale >= 0.04:
                    meaningful_diff = True
                    if effective_rule == "higher":
                        winner = "a" if num_a > num_b else "b"
                    else:
                        winner = "a" if num_a < num_b else "b"
                elif disp_a != disp_b and field.get("score_key"):
                    # Distinct named hardware (e.g., two CPUs with similar heuristic score) still differs visibly
                    meaningful_diff = True
        elif disp_a != disp_b and (key != "price" or (num_a is not None and num_b is not None)):
            meaningful_diff = True

        if winner == "a":
            if key != "price":
                a_wins.append(field["label"])
            key_differences.append(f"{prod_a['model']} leads in {field['label']} ({disp_a} vs {disp_b})")
        elif winner == "b":
            if key != "price":
                b_wins.append(field["label"])
            key_differences.append(f"{prod_b['model']} leads in {field['label']} ({disp_b} vs {disp_a})")

        rows.append({
            "key": key,
            "label": field["label"],
            "value_a": disp_a,
            "value_b": disp_b,
            "winner": winner,
            "meaningful_diff": meaningful_diff,
        })

    verdict = _build_buying_verdict(category_id, prod_a, prod_b, rows, a_wins, b_wins, answers)

    return {
        "category_id": category_id,
        "category_name": cat["name"],
        "product_a": prod_a,
        "product_b": prod_b,
        "rows": rows,
        "key_differences": key_differences[:5],
        "advantages": {
            "a": {"pros": prod_a.get("highlights") or [], "cons": prod_a.get("caveats") or [], "spec_leads": a_wins},
            "b": {"pros": prod_b.get("highlights") or [], "cons": prod_b.get("caveats") or [], "spec_leads": b_wins},
        },
        "practical_considerations": {
            "a": _build_practical_drawbacks(prod_a),
            "b": _build_practical_drawbacks(prod_b),
        },
        "verdict": verdict,
    }
