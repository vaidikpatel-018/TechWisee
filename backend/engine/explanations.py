"""
Human-Friendly Recommendation Explanations & Compromise Notes (Step 2C).

Generates up to 3 concise, scannable, non-technical reasons plus an optional
single compromise note per recommended product:
- Grounded strictly in verified/listed objective specs, capabilities, and pricing provenance.
- Honest about unverified editorial evaluation ratings and stale/demo pricing;
  never infers guaranteed real-world battery endurance, thermal cooling, or
  camera/audio performance from unverified ratings or single numerical attributes.
- Completely free of ML/vector jargon ("cosine similarity", "feature vectors", etc.).
- Never highlights near-budget stretch as an alarmist over-budget warning badge.
"""

from typing import Any, Dict, List, Optional

from backend.data.compat import get_field_state, get_spec_or_eval
from backend.utils import format_inr


def _are_evaluations_verified(product: Dict[str, Any]) -> bool:
    evals = product.get("evaluations") or {}
    return (
        evals.get("verification_status") == "verified"
        and evals.get("evaluation_origin") != "demo_editorial"
        and bool(evals.get("is_independent_benchmark"))
    )


def _is_demo(product: Dict[str, Any]) -> bool:
    return product.get("is_demo") is not False and product.get("data_origin") != "external"


def _listed_spec(product: Dict[str, Any], key: str) -> Any:
    if _is_demo(product) or get_field_state(product, key) == "present":
        return get_spec_or_eval(product, key)
    return None


def _format_budget_reason(
    product: Dict[str, Any],
    budget_info: Dict[str, Any],
    price_info: Dict[str, Any],
    budget_tradeoff: Dict[str, Any],
) -> Optional[str]:
    if not budget_info.get("has_budget_limit") or not price_info.get("has_price"):
        return None

    target = int(round(budget_info["target_price"]))
    eff_price = float(price_info["effective_price"])
    margin = int(round(target - eff_price))
    ref_type = price_info.get("reference_price_type") or product.get("reference_price_type", "demo_reference")

    if price_info.get("is_verified_offer"):
        retailer = price_info.get("retailer") or "verified retailer"
        ts = price_info.get("last_verified")
        ts_note = f", verified {ts}" if ts else ""
        if budget_tradeoff.get("in_flexible_band"):
            return f"Near {format_inr(target)} target ({retailer}{ts_note})"
        return f"Within {format_inr(target)} limit ({retailer}{ts_note})"

    stale_suffix = "; prior quote stale" if price_info.get("is_stale_fallback") else ""
    permitted_max = float(budget_info.get("permitted_max_price") or target)
    if not _is_demo(product):
        ref_kind = (
            "manufacturer MRP; not a confirmed selling price"
            if ref_type == "official_mrp"
            else "observed offer; unverified current availability"
        )
        if budget_tradeoff.get("in_flexible_band") or (target < eff_price <= permitted_max and not budget_info.get("budget_strict")):
            return f"Near {format_inr(target)} target ({ref_kind}{stale_suffix})"
        if eff_price > (target if budget_info.get("budget_strict") else permitted_max):
            return None
        if budget_info.get("budget_strict"):
            return f"Within {format_inr(target)} limit ({ref_kind}{stale_suffix})"
        return f"Fits {format_inr(target)} target ({ref_kind}{stale_suffix})"

    if budget_tradeoff.get("in_flexible_band") or (target < eff_price <= permitted_max and not budget_info.get("budget_strict")):
        return f"Near {format_inr(target)} target (demo price{stale_suffix}) for higher tier specs"
    if eff_price > (target if budget_info.get("budget_strict") else permitted_max):
        return None

    if ref_type == "importer_estimate" or product.get("lifecycle_status") == "regional_import":
        return f"Demo import estimate ({format_inr(int(round(eff_price)))}) fits {format_inr(target)} target{stale_suffix}"

    if budget_info.get("budget_strict"):
        if margin >= 5000:
            return f"Within {format_inr(target)} limit ({format_inr(margin)} below, demo reference price{stale_suffix})"
        return f"Within {format_inr(target)} limit (demo reference price{stale_suffix})"

    if margin >= 5000:
        return f"Well within {format_inr(target)} target ({format_inr(margin)} below, demo price{stale_suffix})"
    return f"Fits {format_inr(target)} target (demo reference price{stale_suffix})"


def _category_spec_reasons(
    category_id: str,
    product: Dict[str, Any],
    answers: Dict[str, Any],
) -> List[str]:
    reasons: List[str] = []
    verified_evals = _are_evaluations_verified(product)
    rating_qual = "verified test rating" if verified_evals else "demo editorial rating"

    if category_id == "laptops":
        ram_gb = get_spec_or_eval(product, "ram_gb")
        if str(answers.get("ram", "")) in ("8", "16", "32", "64") and ram_gb is not None and ram_gb >= int(answers["ram"]):
            reasons.append(f"Meets your {answers['ram']} GB RAM target ({int(ram_gb)} GB listed)")
        elif ram_gb is not None and ram_gb >= 16 and answers.get("usage") in ("programming", "creative", "gaming"):
            reasons.append(f"{int(ram_gb)} GB RAM suits your multitasking requirements")
        gpu_label = _listed_spec(product, "gpu_label")
        cpu_label = get_spec_or_eval(product, "cpu_label")
        gpu_score = get_spec_or_eval(product, "gpu_score")
        vram = get_spec_or_eval(product, "gpu_vram_gb")
        refresh_hz = get_spec_or_eval(product, "refresh_hz")
        if answers.get("usage") == "gaming":
            if gpu_label and ((gpu_score or 0) >= 7.0 and (_is_demo(product) or verified_evals)):
                hz_part = f" and {int(refresh_hz)}Hz display" if refresh_hz else ""
                reasons.append(f"{gpu_label}{hz_part} (high {rating_qual} for gaming)")
            else:
                if gpu_label and vram:
                    reasons.append(f"{gpu_label} ({int(vram)} GB VRAM) for graphics workloads")
                elif gpu_label:
                    reasons.append(f"Graphics hardware listed: {gpu_label}")
                if refresh_hz is not None and refresh_hz >= 120:
                    reasons.append(f"Its {int(refresh_hz)}Hz display matches your preference for smoother gaming")
        elif answers.get("usage") == "programming" and cpu_label and ram_gb:
            reasons.append(f"Listed with {cpu_label} and {int(ram_gb)} GB RAM")
        elif answers.get("usage") == "creative" and get_spec_or_eval(product, "is_oled_or_wide_gamut"):
            disp = get_spec_or_eval(product, "display_label") or "wide-gamut display"
            reasons.append(f"Wide-gamut {disp} listed for colour work")
        bat_hrs = _listed_spec(product, "battery_hours")
        bat_wh = _listed_spec(product, "battery_wh")
        if bat_hrs is not None and bat_hrs >= 11.0:
            label = "manufacturer-rated / demo battery figure" if _is_demo(product) else "listed battery life"
            reasons.append(f"Up to {bat_hrs:.1f}h {label}")
        elif bat_wh is not None:
            reasons.append(f"{bat_wh:g}Wh battery capacity listed")
        weight_kg = get_spec_or_eval(product, "weight_kg")
        if weight_kg is not None and weight_kg <= 1.35:
            reasons.append(f"Compact {weight_kg:.2f} kg listed weight")

    elif category_id == "smartphones":
        cam_label = get_spec_or_eval(product, "camera_label")
        if (answers.get("usage") == "photography" or answers.get("camera_need") == "pro") and cam_label:
            reasons.append(f"Camera hardware listed: {cam_label}")
        ram_gb = get_spec_or_eval(product, "ram_gb")
        st_gb = get_spec_or_eval(product, "storage_gb")
        if ram_gb is not None and st_gb is not None:
            reasons.append(f"{int(ram_gb)} GB RAM and {int(st_gb)} GB storage listed")
        hz = get_spec_or_eval(product, "refresh_hz")
        panel = get_spec_or_eval(product, "display_panel_or_finish")
        if hz and panel:
            reasons.append(f"{int(hz)}Hz {panel} display")
        bat_mah = _listed_spec(product, "battery_mah")
        if bat_mah is not None and bat_mah >= 4800:
            demo_label = " (demo spec)" if _is_demo(product) else ""
            reasons.append(f"{int(bat_mah):,} mAh rated battery capacity{demo_label}")
        sw_yrs = get_spec_or_eval(product, "software_years")
        if sw_yrs is not None and sw_yrs >= 6:
            reasons.append(f"Up to {int(sw_yrs)} years of OS updates listed")
        chip = get_spec_or_eval(product, "chipset")
        if chip and (get_spec_or_eval(product, "perf_score") or 0) >= 8.8:
            reasons.append(f"Equipped with {chip} SoC (high {rating_qual})")

    elif category_id == "televisions":
        size_in = get_spec_or_eval(product, "size_in")
        panel = get_spec_or_eval(product, "panel_type")
        hz = get_spec_or_eval(product, "refresh_hz")
        res = get_spec_or_eval(product, "resolution")
        if size_in and panel:
            res_part = f" ({res}, native {int(hz or 60)}Hz)" if res else f" (native {int(hz or 60)}Hz)"
            reasons.append(f"{int(size_in)}\" {panel} panel{res_part}")
        if answers.get("room_light") == "bright" and (get_spec_or_eval(product, "brightness_score") or 0) >= 8.8:
            reasons.append(f"High bright-room {rating_qual} (peak brightness not lab-verified)")
        elif answers.get("room_light") == "dark" and (get_spec_or_eval(product, "contrast_score") or 0) >= 9.4:
            reasons.append(f"High dark-room contrast {rating_qual}")
        hdmi21 = get_spec_or_eval(product, "hdmi_21_ports")
        if answers.get("usage") == "gaming" and hdmi21 is not None and hdmi21 >= 2:
            reasons.append(f"{int(hdmi21)}x HDMI 2.1 ports listed for console setups")

    elif category_id == "monitors":
        sz = get_spec_or_eval(product, "size_in")
        res = get_spec_or_eval(product, "resolution_label")
        panel = get_spec_or_eval(product, "panel_type")
        if sz and res:
            desc = f"{sz:g}\" {res}" + (f" {panel}" if panel else "") + " display"
            reasons.append(desc)
        pd = get_spec_or_eval(product, "usbc_pd_watts")
        if pd is not None and pd >= 65:
            reasons.append(f"Listed with {int(pd)}W USB-C power delivery")
        hz = get_spec_or_eval(product, "refresh_hz")
        if hz is not None and hz >= 120:
            if answers.get("usage") == "gaming":
                reasons.append(f"Its {int(hz)}Hz native refresh rate suits high-frame-rate gaming")
            else:
                reasons.append(f"Listed {int(hz)}Hz native refresh rate")
        bn = get_spec_or_eval(product, "brightness_nits")
        if bn is not None:
            reasons.append(f"{int(bn)} nits listed typical brightness")

    elif category_id == "cameras":
        sf = get_spec_or_eval(product, "sensor_format")
        mp = get_spec_or_eval(product, "megapixels")
        vl = get_spec_or_eval(product, "video_label")
        if sf and vl:
            mp_part = f", {mp:g} MP" if mp is not None else ""
            reasons.append(f"{sf} sensor{mp_part}, {vl} video mode listed")
        ibis = get_spec_or_eval(product, "ibis_stops")
        if ibis is not None and ibis >= 5.0:
            reasons.append(f"Listed with {ibis:g}-stop in-body image stabilization")
        wg = get_spec_or_eval(product, "weight_g")
        if wg is not None and wg <= 500:
            reasons.append(f"Lightweight {int(wg)} g body spec")

    elif category_id == "headphones":
        ff = get_spec_or_eval(product, "form_factor")
        sp = get_spec_or_eval(product, "sound_profile")
        if ff:
            reasons.append(f"{ff}" + (f" ({sp} tuning)" if sp else ""))
        anc = get_spec_or_eval(product, "anc_score")
        if answers.get("anc_need") != "none" and anc is not None and anc >= 8.5:
            reasons.append(f"Active noise cancellation enabled (high {rating_qual})")
        bat = get_spec_or_eval(product, "battery_hours")
        if get_spec_or_eval(product, "is_wireless") and bat is not None:
            reasons.append(f"Up to {int(bat)}h rated wireless battery spec")
        elif get_spec_or_eval(product, "is_wired") and answers.get("usage") in ("studio", "music"):
            reasons.append("Passive wired signal path with no battery required")
        if (product.get("capabilities") or {}).get("has_microphone") is True:
            reasons.append("Built-in microphone listed for calls")

    elif category_id == "microphones":
        cap = get_spec_or_eval(product, "capsule_type")
        pol = get_spec_or_eval(product, "polar_pattern")
        conn = get_spec_or_eval(product, "connection_type")
        if (product.get("capabilities") or {}).get("supports_usb") is True and answers.get("connection") != "xlr":
            reasons.append("Supports USB connectivity for your recording setup")
        if cap and conn:
            pol_part = f" ({pol})" if pol else ""
            reasons.append(f"{cap}{pol_part} capsule with {conn} output")
        sr = get_spec_or_eval(product, "sample_rate")
        if sr:
            reasons.append(f"Listed {sr} capture support")
        if (get_spec_or_eval(product, "noise_rejection_score") or 0) >= 8.5:
            reasons.append(f"Strong ambient-noise score in {rating_qual}s")

    elif category_id == "speakers":
        st = get_spec_or_eval(product, "speaker_type")
        rms = get_spec_or_eval(product, "watts_rms")
        if st and rms:
            reasons.append(f"{st} design ({rms:g}W continuous RMS output)")
        elif st:
            reasons.append(f"{st} speaker form factor")
        conn = get_spec_or_eval(product, "connectivity")
        if conn:
            reasons.append(f"Connectivity listed: {conn}")
        bat = get_spec_or_eval(product, "battery_hours")
        if get_spec_or_eval(product, "is_battery_powered") and bat is not None:
            reasons.append(f"Battery-powered portability (up to {bat:g}h rated)")

    elif category_id == "keyboards":
        lay = get_spec_or_eval(product, "layout")
        sw = get_spec_or_eval(product, "switch_type")
        if lay and sw:
            reasons.append(f"{lay} layout with {sw} switches")
        conn = get_spec_or_eval(product, "connectivity")
        if conn:
            reasons.append(f"Connectivity listed: {conn}")
        if get_spec_or_eval(product, "hot_swappable") is True:
            reasons.append("Hot-swappable switch sockets listed")

    elif category_id == "mice":
        wg = get_spec_or_eval(product, "weight_g")
        hz = get_spec_or_eval(product, "polling_hz")
        if wg and hz:
            reasons.append(f"{int(wg)} g weight with up to {int(hz)}Hz polling listed")
        elif wg:
            reasons.append(f"{int(wg)} g listed weight")
        elif hz:
            reasons.append(f"Up to {int(hz)}Hz polling rate listed")
        conn = get_spec_or_eval(product, "connectivity")
        if conn:
            reasons.append(f"Connectivity: {conn}")

    elif category_id == "tablets":
        sz = get_spec_or_eval(product, "screen_in")
        chip = get_spec_or_eval(product, "chipset")
        if sz and chip:
            demo_tag = " (demo spec)" if _is_demo(product) else ""
            reasons.append(f"{sz:g}\" display powered by {chip}{demo_tag}")
        ram_gb = get_spec_or_eval(product, "ram_gb")
        st_gb = get_spec_or_eval(product, "storage_gb")
        if ram_gb is not None and st_gb is not None:
            reasons.append(f"{int(ram_gb)} GB RAM and {int(st_gb)} GB storage listed")
        sty = get_spec_or_eval(product, "stylus_support")
        if sty:
            reasons.append(f"Stylus compatibility: {sty}")

    elif category_id == "gaming":
        at = get_spec_or_eval(product, "accessory_type")
        plat = get_spec_or_eval(product, "platform")
        if answers.get("platform") and plat:
            reasons.append(f"Compatible with your selected gaming platform ({plat})")
        if at and plat:
            reasons.append(f"{at} supporting {plat}")
        sf = get_spec_or_eval(product, "special_feature")
        if sf:
            reasons.append(f"Hardware feature listed: {sf}")

    return reasons


def build_compromise_note(
    category_id: str,
    product: Dict[str, Any],
    answers: Dict[str, Any],
    scoring: Dict[str, Any],
    budget_tradeoff: Dict[str, Any],
) -> Optional[str]:
    """Return a single concise, honest trade-off note grounded in reported capabilities."""
    _ = budget_tradeoff
    coverage = scoring.get("evidence_coverage", 1.0)
    missing = scoring.get("missing_features") or []
    if coverage < 0.85 and missing:
        return f"Incomplete spec coverage ({len(missing)} key detail{'s' if len(missing) > 1 else ''} missing)"

    if category_id == "laptops":
        bat = _listed_spec(product, "battery_hours")
        w = get_spec_or_eval(product, "weight_kg")
        if bat is not None and bat < 7.0 and answers.get("usage") != "gaming":
            return f"Shorter ~{bat:g}h rated battery life — best suited near power outlets"
        if w is not None and w >= 2.2:
            return f"Heavier {w:.1f} kg listed weight — less convenient for frequent carry"

    elif category_id == "headphones":
        anc = get_spec_or_eval(product, "anc_score")
        if answers.get("anc_need") == "strong" and anc is not None and anc < 7.5:
            return "Lower demo ANC rating than flagship travel-focused models"
        if product.get("capabilities", {}).get("requires_battery") is True:
            return "Battery charge is required even when connected by cable"

    elif category_id == "monitors":
        pd = get_spec_or_eval(product, "usbc_pd_watts")
        if pd == 0 and answers.get("usbc_need") != "no":
            return "No USB-C laptop charging (DisplayPort/HDMI connection only)"

    elif category_id == "cameras":
        ibis = get_spec_or_eval(product, "ibis_stops")
        if ibis == 0:
            return "No in-body image stabilization (handheld stability depends on lens/technique)"

    return None


def build_product_explanation(
    category_id: str,
    product: Dict[str, Any],
    answers: Dict[str, Any],
    profile: Dict[str, Any],
    budget_info: Dict[str, Any],
    price_info: Dict[str, Any],
    budget_tradeoff: Dict[str, Any],
    scoring: Dict[str, Any],
) -> Dict[str, Any]:
    """Return up to 3 short human-friendly reasons plus an optional compromise note."""
    reasons: List[str] = []

    budget_line = _format_budget_reason(product, budget_info, price_info, budget_tradeoff)
    if budget_line:
        reasons.append(budget_line)

    reasons.extend(_category_spec_reasons(category_id, product, answers))

    preferred = set(profile.get("preferred_brands") or [])
    if product.get("brand") in preferred and len(reasons) < 3:
        reasons.append(f"From your selected brand preference ({product['brand']})")

    if len(reasons) < 2 and _is_demo(product):
        for h in product.get("highlights") or []:
            if len(reasons) >= 3:
                break
            if h not in reasons:
                reasons.append(h)

    seen = set()
    clean_reasons: List[str] = []
    for r in reasons:
        text = str(r).strip()
        if text and text not in seen:
            seen.add(text)
            clean_reasons.append(text)
        if len(clean_reasons) >= 3:
            break

    compromise = build_compromise_note(category_id, product, answers, scoring, budget_tradeoff)
    return {
        "reasons": clean_reasons,
        "compromise_note": compromise,
    }
