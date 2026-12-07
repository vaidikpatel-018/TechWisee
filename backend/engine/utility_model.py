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
    OBJECTIVE_CATEGORIES, body_volume_cm3, dedicated_vram, native_resolution, objective_spec, pixel_density,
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
    """Allocate across distinct requirements before examining any candidate."""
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
        if usage in {"gaming", "creative"} or answers.get("graphics") == "heavy":
            _transfer_weight(weights, "gpu_score", {"gpu_vram_gb": 0.25})
        if usage == "gaming":
            display = {"refresh_hz": 0.40, "pixel_density_ppi": 0.10}
        elif usage == "creative" or answers.get("priority") == "display":
            display = {"native_megapixels": 0.45, "refresh_hz": 0.05}
        else:
            display = {"pixel_density_ppi": 0.45, "refresh_hz": 0.10}
    else:
        if usage in {"gaming", "everyday", ""}:
            _transfer_weight(weights, "perf_score", {"ram_gb": 0.30, "storage_gb": 0.10})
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
        return "present", _piecewise_linear(val, [(15.0, 0.22), (35.0, 0.58), (75.0, 0.86), (150.0, 1.00)])

    # Safe fallback bounded scaling for any unforeseen positive numeric field
    return "present", _piecewise_linear(val, [(0.0, 0.0), (50.0, 0.55), (100.0, 0.88), (200.0, 1.00)])


def _objective_feature_utility(feature, product, category, answers):
    laptop = category == "laptops"
    if feature in ("ram_gb", "storage_gb", "refresh_hz", "software_years", "target_screen_fit"):
        field = "display_size_in" if feature == "target_screen_fit" else feature
        value = objective_spec(product, field)
        if value is None:
            return "unknown_missing", None
        explicit = str(answers.get("ram" if field == "ram_gb" else "storage", ""))
        targets = {"8", "16", "32", "64"} if field == "ram_gb" and laptop else (
            {"256", "512", "1024", "2048"} if field == "storage_gb" and laptop else
            {"128", "256", "512", "1024"} if field == "storage_gb" else set())
        if explicit in targets:
            target = int(explicit)
            if field == "storage_gb":
                target = {1024: 1000, 2048: 2000}.get(target, target)
            return "present", min(1.0, value / target)
        return None  # Reuse the workload curves and screen-size bands.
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
    elif feature in ("weight_kg", "weight_g", "lightweight_fit"):
        value = objective_spec(product, "weight_kg" if laptop else "weight_g")
        anchors = [(1.5, 1), (2.5, 0)] if feature == "lightweight_fit" else (
            [(1.1, 1), (1.5, .8), (2, .45), (3, 0)] if laptop else [(150, 1), (180, .8), (220, .4), (270, 0)])
    elif feature == "gpu_vram_gb":
        value = dedicated_vram(product)
        anchors = [(2, .15), (4, .40), (8, .75), (12, .95), (16, 1)]
    elif feature in ("oled_or_color_fit", "quiet_fit", "upgradeable_fit"):
        capability = {"oled_or_color_fit": "is_oled_or_wide_gamut", "quiet_fit": "is_quiet",
                      "upgradeable_fit": "is_upgradeable"}[feature]
        state = evaluate_capability(product, capability)
        if state == "unknown":
            return "unknown_missing", None
        return ("present", 1.0) if state == "confirmed_true" else ("known_unsupported", 0.0)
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
