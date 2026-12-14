"""
Category Specification Schemas for TechWisee (Phase 2.1 — Step 2A).

Defines formal, category-aware schemas for all 12 electronics categories in
backend/categories/registry.py, enforcing clean boundaries between:
- Objective hardware specifications (`objective_fields`)
- TechWisee editorial/derived evaluation scores (`editorial_score_fields`)
- Missing (`None`), not-applicable (`"not_applicable"`), and genuine zero values (`allow_zero=True`)

Detailed normalization schemas are provided for `laptops` and `smartphones`
first, alongside baseline objective/editorial schemas aligned with `CATEGORIES`
for the remaining 10 categories.
"""

from dataclasses import dataclass, field, replace
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from backend.categories.registry import CATEGORIES


FIELD_VALUE_STATES: Tuple[str, ...] = (
    "present",
    "missing",
    "not_applicable",
    "invalid",
)


@dataclass(frozen=True)
class SpecFieldDef:
    """Declarative specification definition for an objective hardware attribute."""

    key: str
    label: str
    data_type: str  # "str" | "int" | "float" | "bool"
    unit: Optional[str] = None
    required: bool = False
    allow_zero: bool = False
    min_val: Optional[float] = None
    max_val: Optional[float] = None
    registry_alias: Optional[str] = None
    description: str = ""


@dataclass(frozen=True)
class CategorySpecSchema:
    """Schema contract for a single TechWisee category."""

    category_id: str
    objective_fields: Tuple[SpecFieldDef, ...]
    editorial_score_fields: Tuple[str, ...]
    not_applicable_fields: FrozenSet[str] = field(default_factory=frozenset)
    detailed_normalization: bool = False

    def field_map(self) -> Dict[str, SpecFieldDef]:
        return {f.key: f for f in self.objective_fields}

    def required_keys(self) -> List[str]:
        return [f.key for f in self.objective_fields if f.required]

    def is_not_applicable(self, field_key: str) -> bool:
        return field_key in self.not_applicable_fields

    def classify_value(self, field_key: str, val: Any, parse_failed: bool = False) -> str:
        """Distinguish present, genuine zero, missing, not_applicable, and invalid."""
        if self.is_not_applicable(field_key):
            return "not_applicable"
        if parse_failed:
            return "invalid"
        if val is None or (isinstance(val, str) and not val.strip()):
            return "missing"
        spec_def = self.field_map().get(field_key)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val == 0:
            if spec_def and not spec_def.allow_zero:
                return "invalid"
            return "present"
        return "present"


# Editorial evaluation metrics separated from objective manufacturer specs
EDITORIAL_SCORE_FIELDS: Dict[str, Tuple[str, ...]] = {
    "laptops": ("cpu_score", "gpu_score", "display_score", "portability_score"),
    "smartphones": ("perf_score", "camera_score", "display_score", "battery_score"),
    "televisions": ("contrast_score", "brightness_score", "motion_score", "gaming_score"),
    "monitors": ("sharpness_score", "ergonomics_score"),
    "cameras": ("sensor_score", "autofocus_score", "video_score", "portability_score"),
    "headphones": ("sound_score", "anc_score", "mic_score", "comfort_score"),
    "microphones": ("voice_clarity_score", "noise_rejection_score", "build_score", "ease_of_use_score"),
    "keyboards": ("typing_feel_score", "gaming_latency_score", "build_score", "portability_score"),
    "mice": ("sensor_score", "ergo_score"),
    "speakers": ("clarity_score", "bass_score", "portability_score"),
    "tablets": ("perf_score", "display_score", "stylus_score", "portability_score"),
    "gaming": ("precision_score", "durability_score", "feature_score"),
}


PHYSICAL_DIMENSIONS = (
    SpecFieldDef("width_mm", "Body Width", "float", unit="mm", min_val=1, max_val=650),
    SpecFieldDef("length_mm", "Body Length / Depth", "float", unit="mm", min_val=1, max_val=650),
    SpecFieldDef("thickness_mm", "Body Thickness", "float", unit="mm", min_val=1, max_val=100),
)


LAPTOP_FIELDS: Tuple[SpecFieldDef, ...] = (
    SpecFieldDef("processor", "Processor", "str", required=True, registry_alias="cpu_label", description="CPU model string"),
    SpecFieldDef("gpu", "Graphics Processor", "str", required=True, registry_alias="gpu_label", description="Dedicated or integrated GPU"),
    SpecFieldDef("ram_gb", "RAM Capacity", "int", unit="GB", required=True, min_val=4, max_val=256, registry_alias="ram_gb"),
    SpecFieldDef("ram_type", "RAM Type", "str", required=False, description="Memory technology (e.g. DDR5, LPDDR5X)"),
    SpecFieldDef("ram_expandable_max_gb", "Max Expandable RAM", "int", unit="GB", required=False, min_val=4, max_val=512),
    SpecFieldDef("storage_gb", "Storage Capacity", "int", unit="GB", required=True, min_val=64, max_val=16000, registry_alias="storage_gb", description="Decimal GB (1 TB = 1000 GB)"),
    SpecFieldDef("storage_tb_advertised", "Advertised Storage (TB)", "float", unit="TB", required=False, min_val=0.1, max_val=16.0),
    SpecFieldDef("storage_type", "Storage Type", "str", required=False, description="e.g. PCIe SSD, NVMe SSD, SSD"),
    SpecFieldDef("storage_expandable_max_gb", "Max Upgradable Storage", "int", unit="GB", required=False, min_val=64, max_val=32000),
    SpecFieldDef("display_size_in", "Display Size", "float", unit="in", required=True, min_val=10.0, max_val=21.0, registry_alias="screen_in"),
    SpecFieldDef("display_size_cm", "Display Size (cm)", "float", unit="cm", required=False, min_val=25.0, max_val=55.0),
    SpecFieldDef("display_label", "Display Summary", "str", required=False, registry_alias="display_label", description="Compound/legacy display description"),
    SpecFieldDef("resolution_width_px", "Resolution Width", "int", unit="px", required=True, min_val=1024, max_val=8192),
    SpecFieldDef("resolution_height_px", "Resolution Height", "int", unit="px", required=True, min_val=600, max_val=4320),
    SpecFieldDef("resolution_label", "Display Resolution", "str", required=True, registry_alias="display_label"),
    SpecFieldDef("display_panel_or_finish", "Display Panel / Finish", "str", required=False),
    SpecFieldDef("refresh_hz", "Refresh Rate", "int", unit="Hz", required=True, min_val=48, max_val=540, registry_alias="refresh_hz"),
    SpecFieldDef("battery_wh", "Battery Capacity", "float", unit="Wh", required=True, min_val=20.0, max_val=120.0, registry_alias="battery_wh"),
    SpecFieldDef("battery_hours", "Estimated Battery Life", "float", unit="hrs", required=False, min_val=1.0, max_val=36.0, registry_alias="battery_hours"),
    SpecFieldDef("weight_kg", "Weight", "float", unit="kg", required=False, min_val=0.5, max_val=6.0, registry_alias="weight_kg"),
    SpecFieldDef("webcam_label", "Webcam", "str", required=False),
    SpecFieldDef("is_oled_or_wide_gamut", "OLED / Wide Gamut", "bool", required=False, registry_alias="is_oled_or_wide_gamut"),
    SpecFieldDef("is_quiet", "Quiet / Fanless", "bool", required=False, registry_alias="is_quiet"),
    SpecFieldDef("is_upgradeable", "User Upgradeable", "bool", required=False, registry_alias="is_upgradeable"),
)


SMARTPHONE_FIELDS: Tuple[SpecFieldDef, ...] = (
    SpecFieldDef("processor", "Chipset / SoC", "str", required=True, registry_alias="chipset", description="Mobile SoC"),
    SpecFieldDef("gpu", "Integrated GPU", "str", required=False, description="SoC-integrated GPU (optional; missing/unreported when only SoC is given)"),
    SpecFieldDef("ram_gb", "RAM Capacity", "int", unit="GB", required=True, min_val=2, max_val=32, registry_alias="ram_gb"),
    SpecFieldDef("ram_type", "RAM Type", "str", required=False),
    SpecFieldDef("storage_gb", "Storage Capacity", "int", unit="GB", required=True, min_val=32, max_val=4000, registry_alias="storage_gb", description="Decimal GB (1 TB = 1000 GB)"),
    SpecFieldDef("storage_tb_advertised", "Advertised Storage (TB)", "float", unit="TB", required=False, min_val=0.1, max_val=4.0),
    SpecFieldDef("storage_type", "Storage Type", "str", required=False),
    SpecFieldDef("display_size_in", "Display Size", "float", unit="in", required=True, min_val=4.0, max_val=8.5, registry_alias="screen_in"),
    SpecFieldDef("display_size_cm", "Display Size (cm)", "float", unit="cm", required=False, min_val=10.0, max_val=22.0),
    SpecFieldDef("display_label", "Display Summary", "str", required=False, registry_alias="display_label", description="Compound/legacy display description"),
    SpecFieldDef("resolution_width_px", "Resolution Width", "int", unit="px", required=True, min_val=720, max_val=4320),
    SpecFieldDef("resolution_height_px", "Resolution Height", "int", unit="px", required=True, min_val=720, max_val=4320),
    SpecFieldDef("resolution_label", "Display Resolution", "str", required=True, registry_alias="display_label"),
    SpecFieldDef("display_panel_or_finish", "Display Marketing / Panel Type", "str", required=False),
    SpecFieldDef("refresh_hz", "Refresh Rate", "int", unit="Hz", required=True, min_val=60, max_val=240, registry_alias="refresh_hz"),
    SpecFieldDef("battery_mah", "Battery Capacity", "int", unit="mAh", required=True, min_val=1500, max_val=12000, registry_alias="battery_mah"),
    SpecFieldDef("camera_label", "Camera System", "str", required=True, registry_alias="camera_label"),
    SpecFieldDef("has_telephoto", "Optical Telephoto", "bool", required=False, registry_alias="has_telephoto"),
    SpecFieldDef("software_years", "OS Update Support", "int", unit="yrs", required=False, min_val=1, max_val=10, registry_alias="software_years"),
    SpecFieldDef("weight_g", "Weight", "int", unit="g", required=False, min_val=100, max_val=400, registry_alias="weight_g"),
)


_BASELINE_CATEGORY_FIELDS: Dict[str, Tuple[SpecFieldDef, ...]] = {
    "televisions": (
        SpecFieldDef("size_in", "Screen Size", "int", unit="in", required=True, min_val=24, max_val=115),
        SpecFieldDef("resolution", "Resolution", "str", required=True),
        SpecFieldDef("panel_type", "Panel Type", "str", required=True),
        SpecFieldDef("refresh_hz", "Refresh Rate", "int", unit="Hz", required=True, min_val=50, max_val=240),
        SpecFieldDef("hdr_label", "HDR Format Support", "str", required=False),
        SpecFieldDef("audio_watts", "Built-in Audio", "int", unit="W", required=False, allow_zero=True, min_val=0, max_val=200),
        SpecFieldDef("hdmi_21_ports", "HDMI 2.1 Ports", "int", required=False, allow_zero=True, min_val=0, max_val=8),
    ),
    "monitors": (
        SpecFieldDef("size_in", "Screen Size", "float", unit="in", required=True, min_val=15, max_val=57),
        SpecFieldDef("resolution_label", "Resolution", "str", required=True),
        SpecFieldDef("panel_type", "Panel Type", "str", required=True),
        SpecFieldDef("refresh_hz", "Refresh Rate", "int", unit="Hz", required=True, min_val=50, max_val=540),
        SpecFieldDef("color_gamut_pct", "Color Coverage (DCI-P3)", "int", unit="%", required=False, min_val=50, max_val=100),
        SpecFieldDef("usbc_pd_watts", "USB-C Power Delivery", "int", unit="W", required=False, allow_zero=True, min_val=0, max_val=240),
        SpecFieldDef("brightness_nits", "Peak Brightness", "int", unit="nits", required=False, min_val=100, max_val=3000),
    ),
    "cameras": (
        SpecFieldDef("sensor_format", "Sensor Format", "str", required=True),
        SpecFieldDef("megapixels", "Effective Megapixels", "float", unit="MP", required=True, min_val=8.0, max_val=200.0),
        SpecFieldDef("video_label", "Max Video Capability", "str", required=True),
        SpecFieldDef("ibis_stops", "In-Body Stabilization", "float", unit="stops", required=False, allow_zero=True, min_val=0.0, max_val=10.0),
        SpecFieldDef("weight_g", "Body Weight", "int", unit="g", required=False, min_val=150, max_val=2500),
    ),
    "headphones": (
        SpecFieldDef("form_factor", "Form Factor", "str", required=True),
        SpecFieldDef("connectivity", "Connectivity", "str", required=True),
        SpecFieldDef("sound_profile", "Sound Signature", "str", required=False),
        SpecFieldDef("is_wireless", "Wireless Support", "bool", required=True),
        SpecFieldDef("is_wired", "Wired Support", "bool", required=True),
        SpecFieldDef("is_battery_powered", "Battery Powered", "bool", required=True),
        SpecFieldDef("requires_battery", "Requires Battery to Play", "bool", required=False),
        SpecFieldDef("has_microphone", "Built-in Microphone", "bool", required=True),
        SpecFieldDef("power_source", "Power Source", "str", required=False),
        SpecFieldDef("battery_hours", "Battery Life", "int", unit="hrs", required=False, min_val=1, max_val=150),
    ),
    "microphones": (
        SpecFieldDef("capsule_type", "Capsule Type", "str", required=True),
        SpecFieldDef("connection_type", "Connectivity", "str", required=True),
        SpecFieldDef("polar_pattern", "Polar Pattern", "str", required=True),
        SpecFieldDef("sample_rate", "Sample Rate / Bit Depth", "str", required=False),
        SpecFieldDef("supports_usb", "USB Output", "bool", required=True),
        SpecFieldDef("supports_xlr", "XLR Output", "bool", required=True),
    ),
    "keyboards": (
        SpecFieldDef("layout", "Form Factor / Layout", "str", required=True),
        SpecFieldDef("switch_type", "Switch Type", "str", required=True),
        SpecFieldDef("connectivity", "Connectivity", "str", required=True),
        SpecFieldDef("hot_swappable", "Hot-Swappable Switches", "str", required=False),
        SpecFieldDef("mount_style", "Mounting Style", "str", required=False),
    ),
    "mice": (
        SpecFieldDef("weight_g", "Weight", "float", unit="g", required=True, min_val=25, max_val=250),
        SpecFieldDef("sensor_dpi", "Max Sensor DPI", "int", unit="DPI", required=False, min_val=400, max_val=50000),
        SpecFieldDef("polling_hz", "Max Polling Rate", "int", unit="Hz", required=True, min_val=90, max_val=8000),
        SpecFieldDef("shape_style", "Shape & Grip", "str", required=True),
        SpecFieldDef("connectivity", "Connectivity", "str", required=True),
        SpecFieldDef("battery_hours", "Battery Life", "int", unit="hrs", required=False, min_val=10, max_val=1000),
    ),
    "speakers": (
        SpecFieldDef("speaker_type", "Speaker Type", "str", required=True),
        SpecFieldDef("watts_rms", "Output Power", "float", unit="W RMS", required=True, min_val=2.0, max_val=2000.0),
        SpecFieldDef("connectivity", "Connectivity", "str", required=True),
        SpecFieldDef("frequency_low_hz", "Low-End Frequency", "int", unit="Hz", required=False, min_val=15, max_val=200),
        SpecFieldDef("is_battery_powered", "Battery Powered", "bool", required=True),
        SpecFieldDef("requires_battery", "Requires Battery to Play", "bool", required=False),
        SpecFieldDef("power_source", "Power Source", "str", required=False),
        SpecFieldDef("battery_hours", "Battery Life", "int", unit="hrs", required=False, min_val=1, max_val=72),
    ),
    "tablets": (
        SpecFieldDef("screen_in", "Display Size", "float", unit="in", required=True, min_val=7.0, max_val=16.0),
        SpecFieldDef("chipset", "Chipset / SoC", "str", required=True),
        SpecFieldDef("ram_gb", "RAM Capacity", "int", unit="GB", required=True, min_val=2, max_val=32),
        SpecFieldDef("storage_gb", "Storage Capacity", "int", unit="GB", required=True, min_val=32, max_val=4000),
        SpecFieldDef("stylus_support", "Stylus Support", "str", required=False),
        SpecFieldDef("battery_hours", "Battery Life", "float", unit="hrs", required=False, min_val=3.0, max_val=24.0),
        SpecFieldDef("weight_g", "Weight", "int", unit="g", required=False, min_val=200, max_val=1500),
    ),
    "gaming": (
        SpecFieldDef("accessory_type", "Gear Type", "str", required=True),
        SpecFieldDef("platform", "Platform Compatibility", "str", required=True),
        SpecFieldDef("connectivity", "Connectivity", "str", required=True),
        SpecFieldDef("polling_hz", "Polling / Refresh Rate", "int", unit="Hz", required=False, min_val=30, max_val=8000),
        SpecFieldDef("special_feature", "Standout Feature", "str", required=False),
    ),
}


CATEGORY_SPEC_SCHEMAS: Dict[str, CategorySpecSchema] = {
    "laptops": CategorySpecSchema(
        category_id="laptops",
        objective_fields=LAPTOP_FIELDS,
        editorial_score_fields=EDITORIAL_SCORE_FIELDS["laptops"],
        not_applicable_fields=frozenset({"battery_mah", "camera_label"}),
        detailed_normalization=True,
    ),
    "smartphones": CategorySpecSchema(
        category_id="smartphones",
        objective_fields=SMARTPHONE_FIELDS,
        editorial_score_fields=EDITORIAL_SCORE_FIELDS["smartphones"],
        not_applicable_fields=frozenset({"discrete_gpu", "battery_wh", "webcam_label"}),
        detailed_normalization=True,
    ),
}

for _cid in CATEGORIES:
    if _cid in CATEGORY_SPEC_SCHEMAS:
        continue
    CATEGORY_SPEC_SCHEMAS[_cid] = CategorySpecSchema(
        category_id=_cid,
        objective_fields=_BASELINE_CATEGORY_FIELDS[_cid],
        editorial_score_fields=EDITORIAL_SCORE_FIELDS[_cid],
        not_applicable_fields=frozenset(),
        detailed_normalization=False,
    )


EXTERNAL_CATEGORY_SPEC_SCHEMAS = {
    category: replace(CATEGORY_SPEC_SCHEMAS[category], objective_fields=(
        *CATEGORY_SPEC_SCHEMAS[category].objective_fields, *PHYSICAL_DIMENSIONS, *fields,
    ))
    for category, fields in {
        "laptops": (SpecFieldDef("gpu_vram_gb", "Dedicated GPU Memory", "int", unit="GB", min_val=1, max_val=128),),
        "smartphones": (),
    }.items()
}


def get_category_schema(category_id: str, *, external: bool = False) -> CategorySpecSchema:
    if category_id not in CATEGORY_SPEC_SCHEMAS:
        raise ValueError(f"Unsupported category schema: {category_id}")
    schema = CATEGORY_SPEC_SCHEMAS[category_id]
    return EXTERNAL_CATEGORY_SPEC_SCHEMAS.get(category_id, schema) if external else schema
