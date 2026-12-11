"""
User Tech Profile synthesis for TechWisee.
Transforms raw questionnaire answers and mandatory toggles into a structured,
editable consultant profile separating strict constraints from soft priorities.
"""

from typing import Any, Dict, List
from backend.categories.registry import CATEGORIES
from backend.engine.budget_policy import resolve_budget_target
from backend.engine.utility_model import compute_dynamic_weights


def _find_option(question: Dict[str, Any], opt_id: Any) -> Dict[str, Any] | None:
    for opt in question.get("options", []):
        if opt["id"] == opt_id:
            return opt
    return None


def _derive_persona(category_id: str, answers: Dict[str, Any]) -> Dict[str, str]:
    usage = answers.get("usage", "")
    priority = answers.get("priority", "")

    if category_id == "laptops":
        if priority == "performance" or usage == "gaming":
            return {"title": "The Performance Seeker", "summary": "Prioritizes sustained compute, graphics muscle, and thermal headroom."}
        if usage == "creative" or priority == "display":
            return {"title": "The Visual Creator", "summary": "Values color-accurate panels, GPU acceleration, and clean workflows."}
        if priority in ("portability", "battery") or usage in ("college", "business"):
            return {"title": "The All-Day Nomad", "summary": "Needs lightweight mobility and reliable unplugged endurance."}
        if usage == "programming":
            return {"title": "The Systems Builder", "summary": "Optimizes for multi-core speed, generous RAM, and crisp text clarity."}
        if priority == "value":
            return {"title": "The Value Strategist", "summary": "Targets maximum real-world capability per dollar without paying for fluff."}
        return {"title": "The Balanced Specialist", "summary": "Seeks dependable speed, screen clarity, and battery without weak links."}

    if category_id == "smartphones":
        if usage == "photography":
            return {"title": "The Pocket Photographer", "summary": "Values sensor optics, telephoto reach, and natural color science."}
        if usage == "gaming":
            return {"title": "The Mobile Power User", "summary": "Demands peak frame rates, 120Hz responsiveness, and thermal stability."}
        if usage == "battery_work":
            return {"title": "The Endurance Professional", "summary": "Counts on multi-day battery life and long software support."}
        return {"title": "The Everyday Minimalist", "summary": "Wants fluid performance, clean ergonomics, and reliable cameras."}

    if category_id == "televisions":
        if usage == "cinema":
            return {"title": "The Home Cinephile", "summary": "Demands deep contrast, accurate HDR tone mapping, and cinema scale."}
        if usage == "gaming":
            return {"title": "The Living-Room Gamer", "summary": "Prioritizes 120Hz+ VRR, HDMI 2.1 bandwidth, and low input lag."}
        if usage == "bright_sports":
            return {"title": "The Daytime Spectator", "summary": "Needs high-nit glare rejection and crisp motion handling."}
        return {"title": "The Living-Room Curator", "summary": "Balances picture quality, sound, and everyday streaming ease."}

    if category_id == "monitors":
        if usage == "creative":
            return {"title": "The Studio Colorist", "summary": "Requires wide color gamut, calibration accuracy, and sharp resolution."}
        if usage == "gaming":
            return {"title": "The High-Refresh Competitor", "summary": "Chases 165Hz–240Hz+ clarity and near-instant response."}
        return {"title": "The Precision Desk Architect", "summary": "Optimizes for crisp text PPI, single-cable docking, and ergonomics."}

    if category_id == "cameras":
        if usage == "video":
            return {"title": "The Hybrid Filmmaker", "summary": "Prioritizes 4K60 10-bit codecs, stabilization, and reliable AF."}
        if usage == "travel":
            return {"title": "The Street & Travel Explorer", "summary": "Favors compact bodies you will never hesitate to pack."}
        return {"title": "The Visual Storyteller", "summary": "Balances sensor dynamic range, autofocus speed, and tactile dials."}

    if category_id == "headphones":
        if usage == "studio" or usage == "music":
            return {"title": "The Acoustic Purist", "summary": "Values resolution, balanced timbre, and long-session comfort."}
        if usage == "commute":
            return {"title": "The Quiet Traveler", "summary": "Needs class-leading ANC silence and multi-day endurance."}
        return {"title": "The Clear Communicator", "summary": "Prioritizes microphone clarity, comfort, and seamless switching."}

    if category_id == "microphones":
        if usage == "singing":
            return {"title": "The Studio Vocalist", "summary": "Seeks clean condenser detail and dynamic headroom."}
        if usage in ("podcast", "streaming"):
            return {"title": "The Broadcast Creator", "summary": "Needs warm vocal presence with strong room-noise rejection."}
        return {"title": "The Plug-and-Play Presenter", "summary": "Values effortless USB clarity and desk simplicity."}

    if category_id == "keyboards":
        if usage == "gaming":
            return {"title": "The Rapid-Trigger Competitor", "summary": "Optimizes for magnetic/optical actuation speed and low polling latency."}
        if usage == "coding":
            return {"title": "The Tactile Typist", "summary": "Values damped acoustics, gasket comfort, and QMK/VIA programmability."}
        return {"title": "The Quiet Desk Minimalist", "summary": "Prioritizes slim portability, silent switches, and multi-device flow."}

    if category_id == "mice":
        if usage == "esports":
            return {"title": "The Ultralight Precision Gamer", "summary": "Seeks sub-65g agility, optical switches, and high-polling sensors."}
        if usage == "productivity":
            return {"title": "The Ergonomic Strategist", "summary": "Focuses on sculpted wrist comfort, free-spin scrolling, and long battery."}
        return {"title": "The Hybrid Desk Performer", "summary": "Wants an understated design with a flagship gaming sensor."}

    if category_id == "speakers":
        if usage == "desk_studio":
            return {"title": "The Near-Field Listener", "summary": "Prioritizes transparent desk stereo imaging and flat accuracy."}
        if usage == "portable":
            return {"title": "The Outdoor Sound Traveler", "summary": "Needs rugged IP67 durability, compact carry, and long battery life."}
        return {"title": "The Living-Room Audiophile", "summary": "Values wide room-filling soundstage, Wi-Fi streaming, and rich bass."}

    if category_id == "tablets":
        if usage == "drawing":
            return {"title": "The Digital Illustrator", "summary": "Demands laminated high-contrast glass and low-latency stylus precision."}
        if usage == "study":
            return {"title": "The Paperless Scholar", "summary": "Values lightweight note-taking endurance and crisp PDF readability."}
        if usage == "laptop_alt":
            return {"title": "The Modular 2-in-1 Worker", "summary": "Seeks desktop-class silicon and spacious multitasking screens."}
        return {"title": "The Portable Entertainment Reader", "summary": "Focuses on vibrant display contrast, quad speakers, and slim comfort."}

    if category_id == "gaming":
        if usage == "competitive":
            return {"title": "The Precision Challenger", "summary": "Prioritizes Hall-effect zero-drift sticks, rear paddles, and 1000Hz polling."}
        if usage == "streaming":
            return {"title": "The Broadcast Streamer", "summary": "Needs clean 4K passthrough capture and tactile macro control."}
        return {"title": "The Versatile Player", "summary": "Balances cross-platform compatibility, battery endurance, and durability."}

    return {"title": "The Informed Buyer", "summary": "Focused on purposeful specs matched to real-world use."}


def build_tech_profile(
    category_id: str,
    answers: Dict[str, Any],
    mandatory_flags: Dict[str, bool] | None = None,
) -> Dict[str, Any]:
    """Build a structured, human-readable user preference profile."""
    if category_id not in CATEGORIES:
        raise ValueError(f"Unknown category: {category_id}")

    cat = CATEGORIES[category_id]
    flags = mandatory_flags or {}
    questions_by_id = {q["id"]: q for q in cat["questionnaire"]}

    persona = _derive_persona(category_id, answers)

    # Budget summary (flexible target by default unless user explicitly enforces strict mode)
    budget_info = resolve_budget_target(category_id, answers, flags)
    max_price = budget_info["max_price"]
    budget_strict = budget_info["budget_strict"]
    budget_label = budget_info["budget_label"]

    # Usage summary
    usage_q = questions_by_id.get("usage")
    usage_opt = _find_option(usage_q, answers.get("usage")) if usage_q else None
    purpose_label = usage_opt["label"] if usage_opt else "General purpose"

    # Mandatory conditions vs soft requirements
    mandatory_conditions: List[str] = []
    important_requirements: List[str] = []
    key_priorities: List[str] = []

    if budget_strict:
        mandatory_conditions.append(f"Strict max budget: {budget_label}")
    elif budget_info["has_budget_limit"]:
        important_requirements.append(f"Target budget: {budget_label} (flexible)")

    for q in cat["questionnaire"]:
        qid = q["id"]
        if qid in ("budget", "usage", "preferred_brands"):
            continue
        ans = answers.get(qid)
        if not ans:
            continue
        is_mandatory = bool(flags.get(qid, q.get("mandatory_default", False)))

        if isinstance(ans, list):
            labels = []
            for item in ans:
                if item == "none":
                    continue
                opt = _find_option(q, item)
                if opt:
                    labels.append(opt["label"])
            if labels:
                important_requirements.extend(labels)
        else:
            if ans in ("no_preference", "not_sure", "none"):
                continue
            opt = _find_option(q, ans)
            if not opt:
                continue
            entry = f"{q['step_label']}: {opt['label']}"
            if is_mandatory and q.get("supports_mandatory_toggle"):
                mandatory_conditions.append(entry)
            else:
                important_requirements.append(entry)
            if qid == "priority":
                key_priorities.append(opt["label"])

    # Preferred brands
    raw_brands = answers.get("preferred_brands", [])
    if isinstance(raw_brands, str):
        raw_brands = [raw_brands]
    brands_q = questions_by_id.get("preferred_brands")
    preferred_brands: List[str] = []
    if brands_q and raw_brands:
        for bid in raw_brands:
            if bid == "no_preference":
                continue
            opt = _find_option(brands_q, bid)
            if opt:
                preferred_brands.append(opt.get("value", opt["label"]))
    if preferred_brands and flags.get("preferred_brands", False):
        mandatory_conditions.append(f"Only brands: {', '.join(preferred_brands)}")

    # Derive key priorities from active Step 2C scoring weights if none explicitly selected
    if not key_priorities:
        weights = compute_dynamic_weights(category_id, answers)
        top_keys = sorted(weights.items(), key=lambda kv: kv[1], reverse=True)[:3]
        pretty_map = {
            "cpu_score": "Processor Speed",
            "gpu_score": "Graphics Muscle",
            "ram_gb": "Multitasking RAM",
            "storage_gb": "Storage Headroom",
            "display_score": "Display Quality",
            "battery_hours": "Battery Endurance",
            "battery_score": "Battery Endurance",
            "portability_score": "Lightweight Portability",
            "camera_score": "Camera System",
            "perf_score": "Chipset Performance",
            "contrast_score": "Contrast & Black Levels",
            "brightness_score": "Peak HDR Brightness",
            "motion_score": "Motion Clarity",
            "gaming_score": "Low-Lag Gaming",
            "sharpness_score": "Text & Pixel Sharpness",
            "color_gamut_pct": "Color Accuracy",
            "usbc_pd_watts": "USB-C Docking",
            "refresh_hz": "High Refresh Rate",
            "sensor_score": "Sensor Quality",
            "autofocus_score": "Autofocus Tracking",
            "video_score": "Video Capability",
            "sound_score": "Sound Fidelity",
            "anc_score": "Noise Cancellation",
            "comfort_score": "Long-Session Comfort",
            "mic_score": "Microphone Clarity",
            "voice_clarity_score": "Vocal Detail",
            "noise_rejection_score": "Background Noise Rejection",
            "typing_feel_score": "Typing Feel & Acoustics",
            "gaming_latency_score": "Input Speed",
            "ergo_score": "Wrist Ergonomics",
            "clarity_score": "Audio Clarity",
            "bass_score": "Bass Depth",
            "stylus_score": "Stylus Precision",
            "precision_score": "Input Precision",
            "durability_score": "Build Durability",
            "wireless_fit": "Wireless Freedom",
            "wired_fit": "Wired Signal Path",
            "panel_match_fit": "Panel Preference",
            "telephoto_fit": "Telephoto Reach",
            "target_screen_fit": "Preferred Screen Size",
            "dedicated_gpu_fit": "Dedicated Graphics Capability",
            "battery_wh": "Battery Capacity (Wh)",
            "battery_mah": "Battery Capacity (mAh)",
            "camera_feature_fit": "Camera System Versatility",
            "tv_panel_contrast_fit": "Panel Contrast Capability",
            "tv_resolution_fit": "Native Resolution",
            "tv_gaming_spec_fit": "Gaming Refresh & Resolution",
            "monitor_ppi_fit": "Pixel Density (PPI)",
            "monitor_panel_fit": "Panel Type Suitability",
            "sensor_format_fit": "Sensor Format",
            "video_spec_fit": "Documented Video Modes",
            "microphone_fit": "Built-in Microphone",
            "polar_capsule_noise_fit": "Polar Pattern & Capsule Isolation",
            "usb_plug_play_fit": "USB Plug-and-Play Connection",
            "capsule_usage_fit": "Microphone Capsule Suitability",
            "sample_rate_fit": "Audio Sample Rate",
            "mouse_connectivity_fit": "Mouse Connectivity",
            "sensor_dpi": "Optical Sensor DPI",
            "switch_preference_fit": "Switch Type Suitability",
            "keyboard_latency_fit": "Low-Latency Switch & Link",
            "keyboard_layout_fit": "Keyboard Layout Form Factor",
            "keyboard_connectivity_fit": "Keyboard Connectivity",
            "hot_swappable_fit": "Hot-Swappable Switches",
            "speaker_portability_fit": "Portable Battery Design",
            "frequency_low_hz": "Low-Frequency Extension",
            "speaker_connectivity_role_fit": "Speaker Role & Connectivity",
            "stylus_support_fit": "Stylus Compatibility",
            "accessory_type_fit": "Accessory Category Match",
            "gaming_platform_connectivity_fit": "Platform & Connection Support",
        }
        key_priorities = [pretty_map.get(k, k.replace("_", " ").title()) for k, _ in top_keys]

    return {
        "category_id": category_id,
        "category_name": cat["name"],
        "persona": persona,
        "budget_label": budget_label,
        "budget_strict": budget_strict,
        "max_price": max_price,
        "tolerance_inr": budget_info["tolerance_inr"],
        "permitted_max_price": budget_info["permitted_max_price"],
        "purpose_label": purpose_label,
        "mandatory_conditions": mandatory_conditions,
        "important_requirements": important_requirements,
        "preferred_brands": preferred_brands,
        "key_priorities": key_priorities,
        "answers": answers,
        "mandatory_flags": flags,
    }
