"""
Transparent Weighted Utility & Evidence-Coverage Scoring Model (Step 2C).

Replaces sample-dependent MinMaxScaler + cosine similarity with a versioned,
domain-anchored weighted multi-attribute utility model:
- Domain-anchored piecewise/saturating/target-range utility curves u_j(x) in [0, 1]
  so unrelated extreme catalog outliers never destabilize valid candidate rankings.
- Workload-aware diminishing returns (e.g., 16 GB RAM nearly saturates basic
  student/office work vs sustained gains at 32 GB+ for heavy engineering/creative work).
- Honest separation of `known_suitability`, `evidence_coverage`, and conservative
  uncertainty adjustment so sparse/unverified items cannot outrank qualified products.
- Strict distinction between:
  - `present`: evaluated smoothly via its domain utility curve
  - `unknown_missing`: omitted from known numerator/denominator while reducing `evidence_coverage`
  - `known_unsupported`: explicitly lacked capability required by active weights (0.0 utility inside denominator)
  - `not_applicable` on irrelevant features: excluded cleanly by zeroing weight
"""

from dataclasses import dataclass
import math
from typing import Any, Dict, List, Optional, Tuple

from backend.categories.registry import CATEGORIES
from backend.data.compat import get_field_state, get_spec_or_eval
from backend.engine.constraints import evaluate_capability, evaluate_numeric_spec
from backend.engine.objective_features import (
    OBJECTIVE_CATEGORIES,
    body_volume_cm3,
    dedicated_vram,
    gaming_platform_matches,
    gpu_dedication_state,
    monitor_pixel_density,
    native_resolution,
    objective_spec,
    parse_sample_rate_khz,
    pixel_density,
    smartphone_camera_versatility,
)

ALGORITHM_VERSION = "step2c_weighted_utility_v2"
OBJECTIVE_ALGORITHM_VERSION = "step6i_objective_utility_v1"
LAPTOP_DEALBREAKERS = {
    "lightweight": "lightweight_fit",
    "oled_or_color": "oled_or_color_fit",
    "quiet": "quiet_fit",
    "upgradeable": "upgradeable_fit",
}


@dataclass(frozen=True)
class UtilityScoringConfig:
    """Explicit tunable hyperparameters for the transparent utility ranking model.

    Policy note (non-manipulability, not empirically calibrated):
    Setting `missing_prior_utility = 0.0` paired with a small explicit
    `missing_uncertainty_penalty = 0.05` on unobserved weight guarantees that
    omitting any known specification (including genuine 0.0 utilities) strictly
    cannot raise a candidate's final ranking score.
    """

    algorithm_version: str = ALGORITHM_VERSION
    missing_prior_utility: float = 0.0
    missing_uncertainty_penalty: float = 0.05
    preferred_brand_bonus_pts: float = 3.0
    rating_tiebreaker_max_pts: float = 1.2


DEFAULT_SCORING_CONFIG = UtilityScoringConfig()


def _piecewise_linear(val: float, anchors: List[Tuple[float, float]]) -> float:
    """Evaluate a monotonically pinned piecewise-linear utility curve bounded in [0, 1]."""
    if math.isnan(val) or math.isinf(val):
        return 0.0
    if val <= anchors[0][0]:
        return max(0.0, min(1.0, anchors[0][1]))
    if val >= anchors[-1][0]:
        return max(0.0, min(1.0, anchors[-1][1]))
    for i in range(len(anchors) - 1):
        x0, y0 = anchors[i]
        x1, y1 = anchors[i + 1]
        if x0 <= val <= x1:
            if x1 == x0:
                return y1
            frac = (val - x0) / (x1 - x0)
            return max(0.0, min(1.0, y0 + frac * (y1 - y0)))
    return anchors[-1][1]


def _target_range_utility(val: float, lo: float, hi: float, decay_span: float) -> float:
    """Return 1.0 inside [lo, hi] and smooth linear decay outside that band."""
    if lo <= val <= hi:
        return 1.0
    dist = (lo - val) if val < lo else (val - hi)
    span = max(decay_span, 1e-6)
    return max(0.0, 1.0 - dist / span)


def _clamp01(x: float) -> float:
    if math.isnan(x) or math.isinf(x):
        return 0.0
    return max(0.0, min(1.0, float(x)))


def compute_dynamic_weights(
    category_id: str, answers: Optional[Dict[str, Any]] = None, *, objective: bool = False,
) -> Dict[str, float]:
    """
    Build normalized non-negative preference weights across relevant attributes for `category_id`.

    Zeroes out attributes irrelevant to the user's stated workload (e.g., headphone
    battery/mic weights in passive studio use or speaker portability in desk studio use),
    and integrates soft option preferences cleanly before normalizing to sum 1.0.
    """
    ans = answers or {}
    sc = CATEGORIES[category_id]["scoring_config"]
    usage = str(ans.get("usage", ""))
    weights: Dict[str, float] = dict(sc.get("usage_weight_overrides", {}).get(usage, sc["base_weights"]))

    if category_id == "laptops":
        prio = ans.get("priority")
        if prio == "performance":
            weights["cpu_score"] = weights.get("cpu_score", 0.22) + 0.12
            weights["gpu_score"] = weights.get("gpu_score", 0.10) + 0.08
        elif prio == "battery":
            weights["battery_hours"] = weights.get("battery_hours", 0.14) + 0.18
        elif prio == "portability":
            weights["portability_score"] = weights.get("portability_score", 0.12) + 0.20
        elif prio == "display":
            weights["display_score"] = weights.get("display_score", 0.14) + 0.18

        gfx = ans.get("graphics")
        if gfx == "heavy":
            weights["gpu_score"] = weights.get("gpu_score", 0.15) + 0.18
        elif gfx == "light":
            weights["gpu_score"] = max(0.02, weights.get("gpu_score", 0.10) * 0.35)

        if str(ans.get("ram", "")) in ("16", "32", "64"):
            weights["ram_gb"] = max(weights.get("ram_gb", 0.14), 0.16 if ans.get("ram") == "16" else 0.20)
        if str(ans.get("storage", "")) in ("512", "1024", "2048"):
            weights["storage_gb"] = max(weights.get("storage_gb", 0.10), 0.13)

        bat_need = ans.get("battery_need")
        if bat_need == "critical":
            weights["battery_hours"] = max(weights.get("battery_hours", 0.14), 0.22) + 0.06
        elif bat_need == "desk":
            weights["battery_hours"] = 0.02

        if ans.get("screen_size") in ("compact", "medium", "large"):
            weights["target_screen_fit"] = 0.09

        deals = ans.get("dealbreakers", [])
        if isinstance(deals, list) and any(d != "none" for d in deals):
            weights["dealbreaker_fit"] = 0.09

    elif category_id == "smartphones":
        cam = ans.get("camera_need")
        if cam == "pro":
            weights["camera_score"] = weights.get("camera_score", 0.24) + 0.14
            weights["telephoto_fit"] = 0.08
        elif cam == "basic":
            weights["camera_score"] = max(0.06, weights.get("camera_score", 0.20) * 0.5)

        bat = ans.get("battery_need")
        if bat == "critical":
            weights["battery_score"] = weights.get("battery_score", 0.20) + 0.12
        if str(ans.get("storage", "")) in ("256", "512", "1024"):
            weights["storage_gb"] = max(weights.get("storage_gb", 0.08), 0.12)
        if ans.get("display_pref") in ("compact", "large"):
            weights["target_screen_fit"] = 0.09

    elif category_id == "televisions":
        light = ans.get("room_light")
        if light == "bright":
            weights["brightness_score"] = weights.get("brightness_score", 0.22) + 0.16
        elif light == "dark":
            weights["contrast_score"] = weights.get("contrast_score", 0.24) + 0.16

        if ans.get("panel_pref") in ("oled", "miniled"):
            weights["panel_match_fit"] = 0.11
        if ans.get("screen_size") in ("compact", "standard", "large", "xl"):
            weights["size_in"] = max(weights.get("size_in", 0.10), 0.14)

    elif category_id == "monitors":
        usbc = ans.get("usbc_need")
        if usbc == "yes":
            weights["usbc_pd_watts"] = max(weights.get("usbc_pd_watts", 0.12), 0.19)
        elif usbc == "no":
            weights["usbc_pd_watts"] = 0.0

    elif category_id == "cameras":
        vres = ans.get("video_res")
        if vres == "4k60":
            weights["video_score"] = weights.get("video_score", 0.20) + 0.10
        exp = ans.get("experience")
        if exp == "beginner":
            weights["portability_score"] = weights.get("portability_score", 0.12) + 0.08
        elif exp == "pro":
            weights["sensor_score"] = weights.get("sensor_score", 0.22) + 0.08

    elif category_id == "headphones":
        conn = ans.get("connectivity")
        anc = ans.get("anc_need")
        require_mic = (
            ans.get("microphone") in ("required", "yes", True)
            or bool(ans.get("require_microphone"))
            or usage == "calls"
        )

        # Respect user ANC preference cleanly
        if anc == "strong":
            weights["anc_score"] = weights.get("anc_score", 0.22) + 0.18
        elif anc == "none":
            weights["anc_score"] = 0.0
            weights["sound_score"] = weights.get("sound_score", 0.28) + 0.14

        # Zero out battery & mic when irrelevant (studio or wired music listening)
        if usage == "studio" or conn == "wired" or (usage == "music" and conn != "wireless"):
            weights["battery_hours"] = 0.0
            if not require_mic:
                weights["mic_score"] = 0.0
        if conn == "wired":
            weights["wired_fit"] = 0.12
        elif conn == "wireless" or usage == "commute":
            weights["wireless_fit"] = 0.12
        if anc == "none" and usage in ("studio", "music"):
            weights["open_back_fit"] = 0.06
        if require_mic:
            weights["mic_score"] = max(weights.get("mic_score", 0.15), 0.30)

    elif category_id == "microphones":
        conn = ans.get("connection")
        if conn in ("usb", "xlr"):
            weights["connection_fit"] = 0.09
        if ans.get("room_noise") == "noisy":
            weights["noise_rejection_score"] = weights.get("noise_rejection_score", 0.32) + 0.16
            weights["dynamic_capsule_fit"] = 0.08

    elif category_id == "speakers":
        if usage in ("desk_studio", "home_hifi"):
            weights["portability_score"] = 0.0
        elif usage == "portable":
            weights["battery_hours"] = 0.14

    if objective and category_id in OBJECTIVE_CATEGORIES:
        _allocate_objective_weights(weights, category_id, ans)
    clean = {k: max(0.0, float(v)) for k, v in weights.items() if float(v) > 0.0}
    total = sum(clean.values())
    if total <= 0.0:
        return {}
    return {k: v / total for k, v in clean.items()}


def _transfer_weight(weights, feature, shares):
    original = weights.get(feature, 0.0)
    for target, fraction in shares.items():
        weights[target] = weights.get(target, 0.0) + original * fraction
    weights[feature] = original * (1 - sum(shares.values()))


def _allocate_objective_weights(weights, category, answers):
    """Allocate across distinct objective requirements before examining any candidate."""
    usage = str(answers.get("usage") or "")
    if category == "laptops":
        deals = answers.get("dealbreakers")
        selected = [feature for option, feature in LAPTOP_DEALBREAKERS.items()
                    if isinstance(deals, list) and option in deals]
        refinement_weight = weights.pop("dealbreaker_fit", 0.0)
        for feature in selected:
            weights[feature] = refinement_weight / len(selected)
        mass_feature = "lightweight_fit" if "lightweight_fit" in selected else "weight_kg"
        _transfer_weight(weights, "portability_score", {mass_feature: 0.50, "body_volume_cm3": 0.20})
        if usage in {"programming", "college", "office", "business", "general"}:
            _transfer_weight(weights, "cpu_score", {"ram_gb": 0.25, "storage_gb": 0.10})
        elif usage in {"gaming", "creative"}:
            _transfer_weight(weights, "cpu_score", {"ram_gb": 0.15, "storage_gb": 0.10})
        if usage in {"gaming", "creative"} or answers.get("graphics") in ("heavy", "moderate"):
            gpu_shares = {"dedicated_gpu_fit": 0.35}
            if usage in {"gaming", "creative"} or answers.get("graphics") == "heavy":
                gpu_shares["gpu_vram_gb"] = 0.25
            _transfer_weight(weights, "gpu_score", gpu_shares)
        if weights.get("battery_hours", 0.0) > 0.0:
            _transfer_weight(weights, "battery_hours", {"battery_wh": 0.45})
        if usage == "gaming":
            display = {"refresh_hz": 0.40, "pixel_density_ppi": 0.10}
        elif usage == "creative" or answers.get("priority") == "display":
            display = {"native_megapixels": 0.45, "refresh_hz": 0.05}
        else:
            display = {"pixel_density_ppi": 0.45, "refresh_hz": 0.10}
        _transfer_weight(weights, "display_score", display)
        return

    if category == "smartphones":
        if usage in {"gaming", "everyday", ""}:
            _transfer_weight(weights, "perf_score", {"ram_gb": 0.30, "storage_gb": 0.10})
        else:
            _transfer_weight(weights, "perf_score", {"ram_gb": 0.22, "storage_gb": 0.10})
        _transfer_weight(weights, "battery_score", {"battery_mah": 0.55})
        _transfer_weight(weights, "camera_score", {"camera_feature_fit": 0.45})
        if usage == "gaming":
            display = {"refresh_hz": 0.45, "pixel_density_ppi": 0.10}
        elif answers.get("display_pref") == "large":
            display = {"native_megapixels": 0.35, "refresh_hz": 0.25}
        elif answers.get("display_pref") == "compact":
            display = {"pixel_density_ppi": 0.20, "weight_g": 0.20, "body_volume_cm3": 0.10}
        else:
            display = {"pixel_density_ppi": 0.25, "refresh_hz": 0.20}
            if usage in {"everyday", ""}:
                display.update(weight_g=0.10, body_volume_cm3=0.05)
        _transfer_weight(weights, "display_score", display)
        return

    if category == "televisions":
        _transfer_weight(weights, "contrast_score", {"tv_panel_contrast_fit": 0.55, "tv_resolution_fit": 0.15})
        _transfer_weight(weights, "motion_score", {"refresh_hz": 0.70})
        if weights.get("gaming_score", 0.0) > 0.0:
            _transfer_weight(weights, "gaming_score", {"tv_gaming_spec_fit": 0.55})
        return

    if category == "monitors":
        _transfer_weight(weights, "sharpness_score", {"monitor_ppi_fit": 0.70})
        _transfer_weight(weights, "color_gamut_pct", {"monitor_panel_fit": 0.35})
        ergo_shares = {"size_in": 0.35}
        if weights.get("refresh_hz", 0.0) <= 0.0:
            ergo_shares["refresh_hz"] = 0.20
        _transfer_weight(weights, "ergonomics_score", ergo_shares)
        return

    if category == "cameras":
        sensor_shares = {"sensor_format_fit": 0.55}
        if weights.get("megapixels", 0.0) <= 0.0:
            sensor_shares["megapixels"] = 0.18
        _transfer_weight(weights, "sensor_score", sensor_shares)
        _transfer_weight(weights, "video_score", {"video_spec_fit": 0.70})
        return

    if category == "headphones":
        if weights.get("mic_score", 0.0) > 0.0:
            _transfer_weight(weights, "mic_score", {"microphone_fit": 0.50})
        return

    if category == "microphones":
        if answers.get("connection") in ("usb", "xlr"):
            weights["connection_fit"] = max(weights.get("connection_fit", 0.0), 0.14)
        _transfer_weight(weights, "noise_rejection_score", {"polar_capsule_noise_fit": 0.45})
        _transfer_weight(weights, "ease_of_use_score", {"usb_plug_play_fit": 0.55})
        _transfer_weight(weights, "voice_clarity_score", {"capsule_usage_fit": 0.35, "sample_rate_fit": 0.20})
        return

    if category == "mice":
        ergo_key = "weight_g"
        _transfer_weight(weights, "ergo_score", {ergo_key: 0.50, "mouse_connectivity_fit": 0.25})
        _transfer_weight(weights, "sensor_score", {"sensor_dpi": 0.35})
        return

    if category == "keyboards":
        _transfer_weight(weights, "typing_feel_score", {"switch_preference_fit": 0.55})
        _transfer_weight(weights, "gaming_latency_score", {"keyboard_latency_fit": 0.55})
        _transfer_weight(weights, "portability_score", {"keyboard_layout_fit": 0.35, "keyboard_connectivity_fit": 0.30})
        _transfer_weight(weights, "build_score", {"hot_swappable_fit": 0.25})
        return

    if category == "speakers":
        _transfer_weight(weights, "portability_score", {"speaker_portability_fit": 0.55})
        _transfer_weight(weights, "bass_score", {"frequency_low_hz": 0.35})
        _transfer_weight(weights, "clarity_score", {"speaker_connectivity_role_fit": 0.35})
        return

    if category == "tablets":
        _transfer_weight(weights, "perf_score", {"ram_gb": 0.35, "storage_gb": 0.15})
        _transfer_weight(weights, "display_score", {"size_in": 0.45})
        _transfer_weight(weights, "portability_score", {"weight_g": 0.55})
        _transfer_weight(weights, "stylus_score", {"stylus_support_fit": 0.60})
        return

    if category == "gaming":
        _transfer_weight(weights, "precision_score", {"accessory_type_fit": 0.40})
        _transfer_weight(weights, "feature_score", {"gaming_platform_connectivity_fit": 0.45})


def _is_heavy_ram_workload(category_id: str, answers: Dict[str, Any]) -> bool:
    if category_id != "laptops":
        return True
    usage = str(answers.get("usage", ""))
    if usage in ("programming", "gaming", "creative"):
        return True
    if answers.get("graphics") == "heavy":
        return True
    if str(answers.get("ram", "")) in ("32", "64"):
        return True
    return False


def _evaluate_special_fit_feature(
    feat_key: str,
    product: Dict[str, Any],
    category_id: str,
    answers: Dict[str, Any],
) -> Tuple[str, Optional[float]]:
    """Evaluate structured categorical/capability fit features without arbitrary bonuses."""
    if feat_key == "target_screen_fit":
        state, size_val = evaluate_numeric_spec(product, "screen_in")
        if state != "present" or size_val is None:
            return "unknown_missing", None
        if category_id == "laptops":
            bands = {"compact": (13.0, 14.5), "medium": (14.6, 16.5), "large": (16.0, 18.0)}
            lo, hi = bands.get(str(answers.get("screen_size")), (13.0, 16.5))
            return "present", _target_range_utility(size_val, lo, hi, decay_span=2.5)
        bands_ph = {"compact": (5.8, 6.36), "large": (6.6, 7.2)}
        lo, hi = bands_ph.get(str(answers.get("display_pref")), (6.0, 6.9))
        return "present", _target_range_utility(size_val, lo, hi, decay_span=0.65)

    if feat_key == "dealbreaker_fit":
        deals = [d for d in (answers.get("dealbreakers") or []) if d != "none"]
        if not deals:
            return "not_applicable", None
        parts: List[float] = []
        for d in deals:
            if d == "lightweight":
                st, w = evaluate_numeric_spec(product, "weight_kg")
                if st != "present" or w is None:
                    continue
                parts.append(1.0 if w <= 1.5 else max(0.0, 1.0 - (w - 1.5) / 1.0))
            elif d == "oled_or_color":
                c = evaluate_capability(product, "is_oled_or_wide_gamut")
                if c != "unknown":
                    parts.append(1.0 if c == "confirmed_true" else 0.0)
            elif d == "quiet":
                c = evaluate_capability(product, "is_quiet")
                if c != "unknown":
                    parts.append(1.0 if c == "confirmed_true" else 0.0)
            elif d == "upgradeable":
                c = evaluate_capability(product, "is_upgradeable")
                if c != "unknown":
                    parts.append(1.0 if c == "confirmed_true" else 0.0)
        if not parts:
            return "unknown_missing", None
        return "present", sum(parts) / len(parts)

    if feat_key == "telephoto_fit":
        cap = evaluate_capability(product, "has_telephoto")
        if cap == "confirmed_true":
            return "present", 1.0
        if cap == "confirmed_false":
            return "known_unsupported", 0.0
        return "unknown_missing", None

    if feat_key == "panel_match_fit":
        raw_panel = get_spec_or_eval(product, "panel_type")
        if raw_panel is None or get_field_state(product, "panel_type") != "present":
            return "unknown_missing", None
        p_str = str(raw_panel).upper()
        wanted = str(answers.get("panel_pref", ""))
        if wanted == "oled":
            return "present", 1.0 if "OLED" in p_str else 0.0
        if wanted == "miniled":
            return "present", 1.0 if "MINI-LED" in p_str else 0.0
        return "present", 0.5

    if feat_key == "wireless_fit":
        cap = evaluate_capability(product, "is_wireless")
        if cap == "confirmed_true":
            return "present", 1.0
        if cap == "confirmed_false":
            return "known_unsupported", 0.0
        return "unknown_missing", None

    if feat_key == "wired_fit":
        cap = evaluate_capability(product, "is_wired")
        if cap == "confirmed_true":
            return "present", 1.0
        if cap == "confirmed_false":
            return "known_unsupported", 0.0
        return "unknown_missing", None

    if feat_key == "open_back_fit":
        ff = get_spec_or_eval(product, "form_factor")
        if ff is None or get_field_state(product, "form_factor") != "present":
            return "unknown_missing", None
        return "present", 1.0 if "open-back" in str(ff).lower() else 0.35

    if feat_key == "connection_fit":
        conn = answers.get("connection")
        cap_key = "supports_usb" if conn == "usb" else "supports_xlr"
        cap = evaluate_capability(product, cap_key)
        if cap == "confirmed_true":
            return "present", 1.0
        if cap == "confirmed_false":
            return "known_unsupported", 0.0
        return "unknown_missing", None

    if feat_key == "dynamic_capsule_fit":
        cap = get_spec_or_eval(product, "capsule_type")
        if cap is None or get_field_state(product, "capsule_type") != "present":
            return "unknown_missing", None
        return "present", 1.0 if "dynamic" in str(cap).lower() else 0.25

    return "unknown_missing", None


def compute_feature_utility(
    feat_key: str,
    product: Dict[str, Any],
    category_id: str,
    answers: Dict[str, Any],
    *,
    objective: bool = False,
) -> Tuple[str, Optional[float]]:
    """
    Evaluate domain utility u in [0, 1] and evidence status for one weighted feature.

    Returns `(status, utility)` where status is one of:
    - `'present'`
    - `'known_unsupported'` (capability confirmed absent while user values it -> 0.0 utility)
    - `'unknown_missing'` (missing/invalid/unconfirmed -> excluded from known numerator & denominator)
    - `'not_applicable'`
    """
    if objective and category_id in OBJECTIVE_CATEGORIES:
        objective_result = _objective_feature_utility(feat_key, product, category_id, answers)
        if objective_result is not None:
            return objective_result
    if feat_key.endswith("_fit"):
        return _evaluate_special_fit_feature(feat_key, product, category_id, answers)

    state, val = evaluate_numeric_spec(product, feat_key)
    if state != "present" or val is None:
        # Distinguish confirmed unsupported capabilities from genuinely unknown missing fields
        if feat_key == "battery_hours" and evaluate_capability(product, "is_battery_powered") == "confirmed_false":
            return "known_unsupported", 0.0
        if feat_key == "mic_score" and evaluate_capability(product, "has_microphone") == "confirmed_false":
            return "known_unsupported", 0.0
        if feat_key == "usbc_pd_watts" and evaluate_capability(product, "supports_usbc_power_delivery") == "confirmed_false":
            return "known_unsupported", 0.0
        if feat_key == "ibis_stops" and evaluate_capability(product, "has_in_body_stabilization") == "confirmed_false":
            return "known_unsupported", 0.0
        return "unknown_missing", None

    # Standard 0..10 editorial metrics (kept cleanly on honest 0..10 rubric)
    if feat_key.endswith("_score"):
        return "present", _clamp01(val / 10.0)

    usage = str(answers.get("usage", ""))

    # Domain-anchored curves for objective specs
    if feat_key == "ram_gb":
        if category_id == "laptops":
            if _is_heavy_ram_workload(category_id, answers):
                return "present", _piecewise_linear(val, [(4.0, 0.10), (8.0, 0.28), (16.0, 0.68), (32.0, 0.95), (64.0, 1.00)])
            # Basic/student/office workloads exhibit strong diminishing returns above 16 GB
            return "present", _piecewise_linear(val, [(4.0, 0.20), (8.0, 0.52), (16.0, 0.90), (32.0, 0.96), (64.0, 1.00)])
        if category_id == "tablets":
            return "present", _piecewise_linear(val, [(4.0, 0.28), (6.0, 0.54), (8.0, 0.78), (12.0, 0.94), (16.0, 1.00)])
        return "present", _piecewise_linear(val, [(4.0, 0.20), (8.0, 0.62), (12.0, 0.86), (16.0, 0.96), (24.0, 1.00)])

    if feat_key == "storage_gb":
        req_st = str(answers.get("storage", ""))
        if req_st in ("1024", "2048"):
            return "present", _piecewise_linear(val, [(128.0, 0.15), (256.0, 0.35), (512.0, 0.66), (1024.0, 0.95), (2048.0, 1.00)])
        if category_id == "smartphones":
            anchors = (
                [(128.0, 0.28), (256.0, 0.68), (512.0, 0.95), (1024.0, 1.00)]
                if req_st == "512"
                else [(64.0, 0.25), (128.0, 0.64), (256.0, 0.91), (512.0, 0.98), (1024.0, 1.00)]
            )
            return "present", _piecewise_linear(val, anchors)
        return "present", _piecewise_linear(val, [(128.0, 0.25), (256.0, 0.58), (512.0, 0.90), (1024.0, 0.97), (2048.0, 1.00)])

    if feat_key == "battery_hours":
        if category_id == "laptops":
            if answers.get("battery_need") == "critical" or answers.get("priority") == "battery":
                return "present", _piecewise_linear(val, [(3.0, 0.05), (5.0, 0.24), (8.0, 0.56), (12.0, 0.88), (16.0, 1.00)])
            return "present", _piecewise_linear(val, [(3.0, 0.12), (5.0, 0.35), (8.0, 0.66), (12.0, 0.92), (16.0, 1.00)])
        if category_id == "headphones":
            return "present", _piecewise_linear(val, [(8.0, 0.20), (18.0, 0.58), (30.0, 0.84), (50.0, 0.96), (80.0, 1.00)])
        if category_id == "mice":
            return "present", _piecewise_linear(val, [(30.0, 0.25), (70.0, 0.72), (120.0, 0.92), (240.0, 1.00)])
        if category_id == "speakers":
            return "present", _piecewise_linear(val, [(4.0, 0.20), (10.0, 0.65), (16.0, 0.88), (24.0, 1.00)])
        if category_id == "tablets":
            return "present", _piecewise_linear(val, [(6.0, 0.25), (9.0, 0.70), (12.0, 0.94), (15.0, 1.00)])
        return "present", _piecewise_linear(val, [(4.0, 0.20), (12.0, 0.75), (24.0, 0.95), (48.0, 1.00)])

    if feat_key == "refresh_hz":
        if usage in ("gaming", "competitive", "esports"):
            return "present", _piecewise_linear(val, [(60.0, 0.20), (120.0, 0.72), (165.0, 0.90), (240.0, 1.00), (360.0, 1.00)])
        # Non-gaming coding/creative/everyday saturates gently above 120 Hz
        return "present", _piecewise_linear(val, [(60.0, 0.58), (90.0, 0.82), (120.0, 0.95), (165.0, 0.98), (240.0, 1.00)])

    if feat_key == "color_gamut_pct":
        return "present", _piecewise_linear(val, [(65.0, 0.15), (85.0, 0.60), (95.0, 0.88), (99.0, 0.99), (100.0, 1.00)])

    if feat_key == "usbc_pd_watts":
        if val <= 0.0:
            return "known_unsupported", 0.0
        return "present", _piecewise_linear(val, [(15.0, 0.32), (65.0, 0.86), (90.0, 0.96), (100.0, 1.00)])

    if feat_key == "brightness_nits":
        return "present", _piecewise_linear(val, [(200.0, 0.20), (350.0, 0.62), (600.0, 0.88), (1000.0, 1.00)])

    if feat_key == "size_in":
        if category_id == "televisions":
            bands = {
                "compact": (42.0, 50.0),
                "standard": (54.0, 58.0),
                "large": (64.0, 68.0),
                "xl": (74.0, 88.0),
            }
            sc_size = str(answers.get("screen_size", ""))
            if sc_size in bands:
                lo, hi = bands[sc_size]
                return "present", _target_range_utility(val, lo, hi, decay_span=22.0)
            return "present", _piecewise_linear(val, [(43.0, 0.45), (55.0, 0.78), (65.0, 0.94), (75.0, 1.00)])
        return "present", _piecewise_linear(val, [(11.0, 0.30), (27.0, 0.80), (34.0, 0.95), (49.0, 1.00)])

    if feat_key == "audio_watts":
        return "present", _piecewise_linear(val, [(16.0, 0.25), (30.0, 0.60), (50.0, 0.88), (70.0, 1.00)])

    if feat_key == "ibis_stops":
        if val <= 0.0:
            return "present", 0.0
        return "present", _piecewise_linear(val, [(0.0, 0.0), (5.0, 0.78), (7.0, 0.94), (8.5, 1.00)])

    if feat_key == "megapixels":
        if usage == "stills" or answers.get("experience") == "pro":
            return "present", _piecewise_linear(val, [(12.0, 0.25), (24.0, 0.68), (33.0, 0.88), (45.0, 0.98), (60.0, 1.00)])
        return "present", _piecewise_linear(val, [(12.0, 0.45), (20.0, 0.76), (26.0, 0.88), (40.0, 0.98), (50.0, 1.00)])

    if feat_key == "software_years":
        return "present", _piecewise_linear(val, [(2.0, 0.20), (3.0, 0.45), (5.0, 0.78), (7.0, 1.00)])

    if feat_key == "polling_hz":
        if usage in ("esports", "competitive", "gaming"):
            return "present", _piecewise_linear(val, [(125.0, 0.12), (500.0, 0.50), (1000.0, 0.78), (4000.0, 0.97), (8000.0, 1.00)])
        # Productivity users see diminishing gains past 1000Hz
        return "present", _piecewise_linear(val, [(90.0, 0.66), (125.0, 0.74), (1000.0, 0.95), (4000.0, 1.00)])

    if feat_key == "watts_rms":
        if usage == "portable":
            return "present", _piecewise_linear(val, [(4.0, 0.45), (10.0, 0.68), (25.0, 0.88), (60.0, 1.00)])
        return "present", _piecewise_linear(val, [(15.0, 0.22), (35.0, 0.58), (75.0, 0.86), (150.0, 1.00)])

    if feat_key == "battery_wh":
        return "present", _piecewise_linear(val, [(40.0, 0.25), (56.0, 0.58), (75.0, 0.85), (95.0, 1.00)])

    if feat_key == "battery_mah":
        return "present", _piecewise_linear(val, [(3500.0, 0.20), (4500.0, 0.55), (5200.0, 0.82), (6500.0, 1.00)])

    if feat_key == "sensor_dpi":
        if usage in ("esports", "competitive", "gaming"):
            return "present", _piecewise_linear(val, [(8000.0, 0.45), (16000.0, 0.78), (25000.0, 0.95), (30000.0, 1.00)])
        return "present", _piecewise_linear(val, [(1000.0, 0.68), (4000.0, 0.92), (8000.0, 1.00)])

    if feat_key == "frequency_low_hz":
        # Lower minimum frequency response indicates deeper bass extension.
        return "present", _piecewise_linear(val, [(35.0, 1.00), (45.0, 0.85), (60.0, 0.60), (95.0, 0.25)])

    if feat_key == "weight_g":
        if category_id == "tablets":
            return "present", _piecewise_linear(val, [(320.0, 1.00), (460.0, 0.82), (550.0, 0.58), (680.0, 0.25)])
        if category_id == "mice":
            if usage in ("esports", "competitive", "gaming"):
                return "present", _piecewise_linear(val, [(50.0, 1.00), (65.0, 0.88), (85.0, 0.52), (120.0, 0.15)])
            return "present", _piecewise_linear(val, [(65.0, 0.82), (95.0, 0.86), (125.0, 0.66), (155.0, 0.35)])

    if feat_key == "size_in":
        if category_id == "monitors":
            if usage in ("gaming", "competitive"):
                return "present", _piecewise_linear(val, [(21.5, 0.45), (24.0, 0.78), (27.0, 0.95), (32.0, 0.90)])
            return "present", _piecewise_linear(val, [(21.5, 0.35), (24.0, 0.65), (27.0, 0.90), (32.0, 0.98), (34.0, 1.00)])
        if category_id == "tablets":
            if usage in ("laptop_alt", "drawing"):
                return "present", _piecewise_linear(val, [(8.5, 0.32), (10.5, 0.68), (11.5, 0.88), (12.4, 0.98), (13.0, 1.00)])
            return "present", _piecewise_linear(val, [(8.3, 0.48), (10.4, 0.78), (11.5, 0.92), (12.4, 1.00)])

    # Safe fallback bounded scaling for any unforeseen positive numeric field
    return "present", _piecewise_linear(val, [(0.0, 0.0), (50.0, 0.55), (100.0, 0.88), (200.0, 1.00)])


def _bool_capability_utility(state: str) -> Tuple[str, Optional[float]]:
    if state == "unknown":
        return "unknown_missing", None
    return ("present", 1.0) if state == "confirmed_true" else ("known_unsupported", 0.0)


def _table_lookup_utility(value: Optional[str], rules: Tuple[Tuple[Tuple[str, ...], float], ...], default: float = 0.5) -> Tuple[str, Optional[float]]:
    if not isinstance(value, str) or not value.strip():
        return "unknown_missing", None
    low = value.lower()
    for tokens, util in rules:
        if any(tok in low for tok in tokens):
            return "present", util
    return "present", default


def _objective_feature_utility(feature, product, category, answers):
    laptop = category == "laptops"
    usage = str(answers.get("usage") or "")

    if feature in ("ram_gb", "storage_gb", "refresh_hz", "software_years", "target_screen_fit"):
        field = "display_size_in" if feature == "target_screen_fit" else feature
        value = objective_spec(product, field)
        if value is None:
            return "unknown_missing", None
        explicit = str(answers.get("ram" if field == "ram_gb" else "storage", ""))
        targets = {"8", "16", "32", "64"} if field == "ram_gb" and laptop else (
            {"256", "512", "1024", "2048"} if field == "storage_gb" and laptop else
            {"128", "256", "512", "1024"} if field == "storage_gb" and category == "smartphones" else set())
        if explicit in targets:
            target = int(explicit)
            if field == "storage_gb":
                target = {1024: 1000, 2048: 2000}.get(target, target)
            return "present", min(1.0, value / target)
        if category == "televisions" and feature == "refresh_hz":
            return "present", _piecewise_linear(value, [(50.0, 0.42), (60.0, 0.52), (100.0, 0.88), (120.0, 0.96), (144.0, 1.00)])
        return None  # Reuse the workload curves and screen-size bands.

    if feature == "size_in" and category == "tablets":
        screen_val = objective_spec(product, "screen_in")
        if screen_val is None:
            return "unknown_missing", None
        anchors = (
            [(8.5, 0.32), (10.5, 0.68), (11.5, 0.88), (12.4, 0.98), (13.0, 1.00)]
            if usage in ("laptop_alt", "drawing")
            else [(8.3, 0.48), (10.4, 0.78), (11.5, 0.92), (12.4, 1.00)]
        )
        return "present", _piecewise_linear(screen_val, anchors)

    if feature == "pixel_density_ppi":
        value = pixel_density(product)
        anchors = [(100, .25), (140, .65), (200, .9), (240, 1)] if laptop else [
            (250, .25), (330, .65), (420, .9), (500, 1)]
    elif feature == "native_megapixels":
        resolution = native_resolution(product)
        value = math.prod(resolution) / 1_000_000 if resolution else None
        anchors = [(1, .20), (2, .60), (4, .90), (8.3, 1)] if laptop else [
            (1, .20), (2.5, .70), (3.5, .92), (4.6, 1)]
    elif feature == "body_volume_cm3":
        value = body_volume_cm3(product)
        anchors = [(800, 1), (1500, .70), (2400, .30), (3200, 0)] if laptop else [
            (75, 1), (95, .75), (125, .40), (160, 0)]
    elif feature in ("weight_kg", "lightweight_fit") or (feature == "weight_g" and category == "smartphones"):
        value = objective_spec(product, "weight_kg" if laptop else "weight_g")
        anchors = [(1.5, 1), (2.5, 0)] if feature == "lightweight_fit" else (
            [(1.1, 1), (1.5, .8), (2, .45), (3, 0)] if laptop else [(150, 1), (180, .8), (220, .4), (270, 0)])
    elif feature == "gpu_vram_gb":
        value = dedicated_vram(product)
        anchors = [(2, .15), (4, .40), (8, .75), (12, .95), (16, 1)]
    elif feature == "dedicated_gpu_fit":
        return _bool_capability_utility(gpu_dedication_state(product))
    elif feature in ("oled_or_color_fit", "quiet_fit", "upgradeable_fit", "microphone_fit"):
        capability = {"oled_or_color_fit": "is_oled_or_wide_gamut", "quiet_fit": "is_quiet",
                      "upgradeable_fit": "is_upgradeable", "microphone_fit": "has_microphone"}[feature]
        return _bool_capability_utility(evaluate_capability(product, capability))
    elif feature == "camera_feature_fit":
        versatility = smartphone_camera_versatility(product)
        return ("present", versatility) if versatility is not None else ("unknown_missing", None)
    elif feature == "tv_panel_contrast_fit":
        return _table_lookup_utility(
            objective_spec(product, "panel_type"),
            ((("oled",), 1.0), (("mini led", "mini-led"), 0.85), (("qled",), 0.68), (("led", "lcd"), 0.45)),
        )
    elif feature == "tv_resolution_fit":
        return _table_lookup_utility(
            objective_spec(product, "resolution"),
            ((("3840", "4k", "7680", "8k"), 1.0), (("1920", "1080", "full hd"), 0.55), (("1366", "720", "hd"), 0.25)),
        )
    elif feature == "tv_gaming_spec_fit":
        res_st, res_u = _objective_feature_utility("tv_resolution_fit", product, category, answers)
        hz_val = objective_spec(product, "refresh_hz")
        if res_st != "present" or res_u is None or hz_val is None:
            return "unknown_missing", None
        hz_u = _piecewise_linear(hz_val, [(50.0, 0.30), (60.0, 0.45), (100.0, 0.88), (120.0, 0.96), (144.0, 1.00)])
        return "present", _clamp01(0.65 * hz_u + 0.35 * res_u)
    elif feature == "monitor_ppi_fit":
        value = monitor_pixel_density(product)
        anchors = [(75, 0.20), (92, 0.52), (109, 0.78), (140, 0.94), (163, 1.00)]
    elif feature == "monitor_panel_fit":
        rules = (
            ((("oled",), 1.0), (("ips",), 0.85), (("va",), 0.68), (("tn",), 0.55))
            if usage == "gaming"
            else ((("oled",), 1.0), (("ips",), 0.88), (("va",), 0.55), (("tn",), 0.25))
        )
        return _table_lookup_utility(objective_spec(product, "panel_type"), rules)
    elif feature == "sensor_format_fit":
        return _table_lookup_utility(
            objective_spec(product, "sensor_format"),
            ((("medium",), 1.0), (("full",), 0.95), (("aps-c", "aps c"), 0.75), (("four thirds", "mft"), 0.60), (("1-inch", "1 inch"), 0.40)),
        )
    elif feature == "video_spec_fit":
        rules = (
            ((("8k",), 1.0), (("4k60", "4k 60"), 1.0), (("4k",), 0.75), (("full hd", "1080"), 0.30))
            if answers.get("video_res") == "4k60"
            else ((("8k",), 1.0), (("4k",), 0.90), (("full hd", "1080"), 0.40))
        )
        return _table_lookup_utility(objective_spec(product, "video_label"), rules)
    elif feature == "polar_capsule_noise_fit":
        cap = str(objective_spec(product, "capsule_type") or "").lower()
        pol = str(objective_spec(product, "polar_pattern") or "").lower()
        if not cap or not pol:
            return "unknown_missing", None
        base = 0.90 if "dynamic" in cap else 0.58
        if "supercardioid" in pol or "hypercardioid" in pol or "cardioid" in pol:
            return "present", base
        return "present", max(0.20, base - 0.30)
    elif feature == "usb_plug_play_fit":
        if answers.get("connection") == "xlr":
            return _bool_capability_utility(evaluate_capability(product, "supports_xlr"))
        usb = evaluate_capability(product, "supports_usb")
        if usb == "confirmed_true":
            return "present", 1.0
        xlr = evaluate_capability(product, "supports_xlr")
        if xlr == "confirmed_true":
            return "present", 0.30
        return ("known_unsupported", 0.0) if usb == "confirmed_false" else ("unknown_missing", None)
    elif feature == "capsule_usage_fit":
        rules = ((("condenser",), 0.95), (("dynamic",), 0.60)) if usage == "singing" else ((("dynamic",), 0.95), (("condenser",), 0.55))
        return _table_lookup_utility(objective_spec(product, "capsule_type"), rules)
    elif feature == "sample_rate_fit":
        value = parse_sample_rate_khz(objective_spec(product, "sample_rate"))
        anchors = [(44.1, 0.65), (48.0, 0.78), (96.0, 1.00), (192.0, 1.00)]
    elif feature == "mouse_connectivity_fit":
        conn = objective_spec(product, "connectivity")
        if not isinstance(conn, str) or not conn.strip():
            return "unknown_missing", None
        low = conn.lower()
        is_low_latency = any(tok in low for tok in ("lightspeed", "receiver", "2.4", "wired", "usb", "wireless"))
        has_wireless = any(tok in low for tok in ("wireless", "bluetooth", "lightspeed", "receiver"))
        if usage in ("esports", "competitive", "gaming"):
            return "present", 0.95 if is_low_latency else 0.30
        return "present", 0.95 if has_wireless else 0.50
    elif feature == "switch_preference_fit":
        sw = objective_spec(product, "switch_type")
        if not isinstance(sw, str) or not sw.strip():
            return "unknown_missing", None
        low = sw.lower()
        pref = str(answers.get("switch_pref") or "").lower()
        if pref == "mechanical":
            return "present", 1.0 if "mechanical" in low or "outemu" in low else (0.70 if "optical" in low else 0.25)
        if pref == "optical":
            return "present", 1.0 if "optical" in low else (0.75 if "mechanical" in low else 0.25)
        if pref in ("silent", "scissor", "low_profile", "membrane"):
            return "present", 1.0 if any(t in low for t in ("scissor", "chiclet", "membrane", "dome", "silent")) else 0.55
        if usage == "gaming":
            return _table_lookup_utility(sw, ((("optical", "analog"), 0.95), (("mechanical", "outemu"), 0.82), (("mecha",), 0.55), (("membrane", "chiclet", "scissor"), 0.35)))
        if usage == "office":
            return _table_lookup_utility(sw, ((("scissor", "chiclet", "silent"), 0.90), (("mechanical", "outemu"), 0.82), (("membrane", "dome"), 0.72), (("optical",), 0.68)))
        return _table_lookup_utility(sw, ((("mechanical", "outemu"), 0.90), (("scissor", "chiclet"), 0.78), (("optical",), 0.75), (("membrane", "dome", "mecha"), 0.55)))
    elif feature == "keyboard_latency_fit":
        conn = str(objective_spec(product, "connectivity") or "").lower()
        sw = str(objective_spec(product, "switch_type") or "").lower()
        if not conn and not sw:
            return "unknown_missing", None
        conn_u = 0.95 if any(t in conn for t in ("2.4", "receiver", "usb", "wired")) else (0.45 if "bluetooth" in conn else 0.65)
        sw_u = 0.95 if ("optical" in sw or "analog" in sw) else (0.80 if "mechanical" in sw or "outemu" in sw else 0.45)
        return "present", _clamp01(0.55 * sw_u + 0.45 * conn_u)
    elif feature == "keyboard_layout_fit":
        rules = (
            ((("60%", "75%", "tkl", "tenkeyless", "compact"), 0.90), (("full",), 0.72))
            if usage == "gaming"
            else ((("75%", "tkl", "tenkeyless", "full"), 0.92), (("compact", "60%"), 0.68))
        )
        return _table_lookup_utility(objective_spec(product, "layout"), rules)
    elif feature == "keyboard_connectivity_fit":
        conn = objective_spec(product, "connectivity")
        if not isinstance(conn, str) or not conn.strip():
            return "unknown_missing", None
        low = conn.lower()
        if usage == "office":
            return "present", 0.95 if ("bluetooth" in low or "2.4" in low or "receiver" in low) else 0.55
        if usage == "gaming":
            return "present", 0.95 if any(t in low for t in ("2.4", "receiver", "usb", "wired")) else 0.40
        return "present", 0.90 if ("bluetooth" in low and ("2.4" in low or "usb" in low)) else 0.78
    elif feature == "hot_swappable_fit":
        hw = objective_spec(product, "hot_swappable")
        if not isinstance(hw, bool):
            return "unknown_missing", None
        return ("present", 1.0) if hw else ("known_unsupported", 0.0)
    elif feature == "speaker_portability_fit":
        st = str(objective_spec(product, "speaker_type") or "").lower()
        batt = evaluate_capability(product, "is_battery_powered")
        if not st or batt == "unknown":
            return "unknown_missing", None
        if usage == "portable":
            if batt == "confirmed_false":
                return "known_unsupported", 0.0
            return "present", 0.95 if "portable" in st else (0.60 if "party" in st else 0.30)
        return "present", 0.85 if st in ("desktop", "home") else 0.65
    elif feature == "speaker_connectivity_role_fit":
        st = str(objective_spec(product, "speaker_type") or "").lower()
        conn = str(objective_spec(product, "connectivity") or "").lower()
        if not st or not conn:
            return "unknown_missing", None
        if usage == "home_hifi":
            return "present", 0.95 if ("home" in st or "wi-fi" in conn) else 0.55
        if usage == "desk_studio":
            return "present", 0.95 if ("desktop" in st or "aux" in conn) else 0.50
        return "present", 0.95 if ("portable" in st and "bluetooth" in conn) else 0.60
    elif feature == "stylus_support_fit":
        raw = objective_spec(product, "stylus_support")
        if raw is None:
            return "unknown_missing", None
        if isinstance(raw, bool):
            return ("present", 1.0) if raw else ("known_unsupported", 0.0)
        low = str(raw).lower()
        if any(t in low for t in ("no", "none", "unsupported")):
            return "known_unsupported", 0.0
        return "present", 1.0
    elif feature == "accessory_type_fit":
        acc = objective_spec(product, "accessory_type")
        if not isinstance(acc, str) or not acc.strip():
            return "unknown_missing", None
        low = acc.lower()
        wanted = str(answers.get("accessory_type") or "").strip().lower()
        if wanted:
            return ("present", 1.0) if wanted in low else ("known_unsupported", 0.0)
        if usage == "competitive":
            if any(t in low for t in ("gamepad", "controller", "wheel")):
                return "present", 0.95
            if any(t in low for t in ("headset", "earbuds")):
                return "present", 0.65
            return "present", 0.20
        if usage == "streaming":
            return "present", 0.90 if any(t in low for t in ("remote", "headset", "earbuds", "controller")) else 0.65
        return "present", 0.85 if any(t in low for t in ("gamepad", "controller", "headset", "earbuds", "remote player")) else 0.65
    elif feature == "gaming_platform_connectivity_fit":
        plat = objective_spec(product, "platform")
        conn = objective_spec(product, "connectivity")
        if not isinstance(plat, str) or not plat.strip():
            return "unknown_missing", None
        wanted_plat = str(answers.get("platform") or "").strip()
        if wanted_plat:
            matched = gaming_platform_matches(plat, wanted_plat)
            if matched is False:
                return "known_unsupported", 0.0
            plat_u = 1.0 if matched else 0.5
        else:
            plat_u = 0.95 if ("," in plat or "/" in plat) else 0.72
        conn_u = 0.90 if isinstance(conn, str) and any(t in conn.lower() for t in ("2.4", "lightspeed", "usb", "wireless", "bluetooth")) else 0.65
        return "present", _clamp01(0.70 * plat_u + 0.30 * conn_u)
    else:
        return None
    return ("present", _piecewise_linear(value, anchors)) if value is not None else ("unknown_missing", None)


def score_candidate(
    product: Dict[str, Any],
    category_id: str,
    answers: Dict[str, Any],
    weights: Dict[str, float],
    preferred_brands: set[str],
    budget_tradeoff: Dict[str, Any],
    config: UtilityScoringConfig = DEFAULT_SCORING_CONFIG,
    *,
    objective: bool = False,
) -> Dict[str, Any]:
    """
    Compute complete transparent suitability, coverage, contributions, and internal rank score.

    Explicitly avoids NaN/Infinity/ZeroDivisionError even when all weighted features are unknown.
    """
    relevant_weight_sum = 0.0
    known_weight_sum = 0.0
    known_weighted_utility_sum = 0.0

    contributions: List[Dict[str, Any]] = []
    missing_features: List[str] = []
    unsupported_features: List[str] = []

    for feat_key, w in weights.items():
        if w <= 0.0:
            continue
        status, util = compute_feature_utility(feat_key, product, category_id, answers, objective=objective)
        if status == "not_applicable":
            # Irrelevant feature skipped completely without distorting denominator
            continue

        relevant_weight_sum += w
        if status in ("present", "known_unsupported") and util is not None:
            safe_u = _clamp01(util)
            known_weight_sum += w
            known_weighted_utility_sum += w * safe_u
            contributions.append({
                "feature": feat_key,
                "weight": round(w, 4),
                "utility": round(safe_u, 4),
                "weighted_contribution": round(w * safe_u, 4),
                "status": status,
            })
            if status == "known_unsupported":
                unsupported_features.append(feat_key)
        else:
            missing_features.append(feat_key)
            contributions.append({
                "feature": feat_key,
                "weight": round(w, 4),
                "utility": None,
                "weighted_contribution": 0.0,
                "status": "unknown_missing",
            })

    if relevant_weight_sum <= 0.0 or known_weight_sum <= 0.0:
        evidence_coverage = 0.0
        known_suitability = 0.0
        coverage_adjusted = 0.0
        uncertainty_penalty = 0.0
    else:
        evidence_coverage = _clamp01(known_weight_sum / relevant_weight_sum)
        known_suitability = _clamp01(known_weighted_utility_sum / known_weight_sum)
        missing_fraction = max(0.0, 1.0 - evidence_coverage)
        uncertainty_penalty = missing_fraction * config.missing_uncertainty_penalty
        # Conservative prior (0.0) + missing-evidence penalty prevents hiding weak specs
        coverage_adjusted = _clamp01(
            evidence_coverage * known_suitability
            + missing_fraction * config.missing_prior_utility
            - uncertainty_penalty
        )

    base_utility_pts = coverage_adjusted * 100.0
    brand_bonus = config.preferred_brand_bonus_pts if product.get("brand") in preferred_brands else 0.0
    value_bonus = float(budget_tradeoff.get("value_bonus_pts", 0.0))
    stretch_penalty = float(budget_tradeoff.get("stretch_penalty_pts", 0.0))

    raw_rating = product.get("rating")
    rating_bonus = 0.0
    if known_weight_sum > 0.0 and isinstance(raw_rating, (int, float)) and not isinstance(raw_rating, bool):
        r_val = float(raw_rating)
        if not math.isnan(r_val) and not math.isinf(r_val) and r_val > 0.0:
            rating_bonus = max(0.0, min(config.rating_tiebreaker_max_pts, ((r_val - 3.5) / 1.5) * config.rating_tiebreaker_max_pts))

    net_adjustment = brand_bonus + value_bonus + rating_bonus - stretch_penalty
    internal_score = max(0.0, min(100.0, base_utility_pts + net_adjustment))

    contributions.sort(key=lambda item: item["weighted_contribution"], reverse=True)

    return {
        "algorithm_version": OBJECTIVE_ALGORITHM_VERSION if objective else config.algorithm_version,
        "known_suitability": round(known_suitability, 4),
        "evidence_coverage": round(evidence_coverage, 4),
        "evidence_coverage_unrounded": evidence_coverage,
        "coverage_adjusted_utility": round(coverage_adjusted, 4),
        "suitability_score": round(coverage_adjusted * 100.0, 2),
        "internal_rank_score": round(internal_score, 2),
        "missing_features": missing_features,
        "unsupported_features": unsupported_features,
        "feature_contributions": contributions,
        "score_breakdown": {
            "weighted_known_suitability": round(known_suitability * 100.0, 1),
            "evidence_coverage_ratio": round(evidence_coverage, 3),
            "uncertainty_penalty": round(-(uncertainty_penalty * 100.0), 2),
            "coverage_adjusted_utility": round(base_utility_pts, 1),
            "preference_alignment": round(brand_bonus + rating_bonus, 1),
            "value_headroom": round(value_bonus, 2),
            "budget_stretch_penalty": round(-stretch_penalty, 2),
        },
    }
