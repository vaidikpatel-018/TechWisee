"""Scoped objective inputs and deterministic suitability helpers across all 12 categories."""

import math
import re
from typing import Optional, Tuple

from backend.categories.registry import CATEGORIES
from backend.categories.spec_schemas import get_category_schema
from backend.data.compat import get_field_state, get_spec_or_eval


OBJECTIVE_CATEGORIES = frozenset(CATEGORIES.keys())
RESOLUTION_INPUTS = ("resolution_width_px", "resolution_height_px")
DIMENSION_INPUTS = ("width_mm", "length_mm", "thickness_mm")
OLED_PANEL = re.compile(r"(?:(?:ltpo|ltps)\s+)?(?:oled|p[- ]?oled|(?:super\s+)?amoled|qd[- ]?oled)", re.I)
DEDICATED_MEMORY = re.compile(r"\b([1-9]\d*)\s*GB\s+GDDR\dX?\b", re.I)
DISCRETE_GPU_TOKENS = re.compile(r"\b(?:rtx|gtx|radeon\s+rx|radeon\s+pro|arc\s+pro)\b", re.I)
INTEGRATED_GPU_TOKENS = re.compile(
    r"\b(?:integrated|uhd|iris|intel\s+graphics|intel\s+arc(?:\s+graphics)?(?:\s+\d+v)?|amd\s+radeon\s+graphics|radeon\s+8060s)\b",
    re.I,
)
DIM_PAIR_RE = re.compile(r"(\d{3,5})\s*[xX×*]\s*(\d{3,5})")


def objective_spec(product, field):
    """Read a present, schema-valid objective input through the compatibility view."""
    if get_field_state(product, field) != "present":
        return None
    value = get_spec_or_eval(product, field)
    definition = get_category_schema(product["category"], external=True).field_map()[field]
    if definition.data_type == "str":
        return value.strip() if isinstance(value, str) and value.strip() else None
    if type(value) not in (int, float) or (definition.min_val is not None and value < definition.min_val) or (
        definition.max_val is not None and value > definition.max_val
    ):
        return None
    if not math.isfinite(value) or (definition.data_type == "int" and int(value) != value):
        return None
    return value


def panel_is_oled(product):
    """Only an unambiguous OLED technology establishes the OLED arm of the preference."""
    panel = objective_spec(product, "display_panel_or_finish")
    return bool(panel and OLED_PANEL.fullmatch(panel))


def native_resolution(product):
    width, height = (objective_spec(product, name) for name in RESOLUTION_INPUTS)
    label = objective_spec(product, "resolution_label")
    dimensions = re.fullmatch(r"(\d{1,5})\s*[x×]\s*(\d{1,5})", label or "", re.I)
    if dimensions and (width, height) != tuple(map(int, dimensions.groups())):
        return None
    return (width, height) if width is not None and height is not None else None


def pixel_density(product):
    resolution = native_resolution(product)
    diagonal = objective_spec(product, "display_size_in")
    return math.hypot(*resolution) / diagonal if resolution and diagonal else None


def body_volume_cm3(product):
    dimensions = [objective_spec(product, name) for name in DIMENSION_INPUTS]
    return math.prod(dimensions) / 1000 if all(value is not None for value in dimensions) else None


def dedicated_vram(product):
    """Read a documented capacity or an explicit GB GDDR label on the configuration GPU."""
    capacity = objective_spec(product, "gpu_vram_gb")
    gpu = objective_spec(product, "gpu")
    if gpu and re.search(r"\b(?:integrated|shared|optional|or|up to)\b|[/|]", gpu, re.I):
        return None
    amounts = DEDICATED_MEMORY.findall(gpu or "")
    from_label = int(amounts[0]) if len(amounts) == 1 and len(amounts[0]) <= 3 else None
    if from_label is not None and not 1 <= from_label <= 128:
        from_label = None
    if capacity is not None and from_label is not None and capacity != from_label:
        return None
    if capacity is None and get_field_state(product, "gpu_vram_gb") in {"present", "invalid"}:
        return None
    return capacity if capacity is not None else from_label


def gpu_dedication_state(product) -> str:
    """Classify laptop GPU capability deterministically without assuming unverified performance."""
    caps = product.get("capabilities") or {}
    if isinstance(caps.get("has_dedicated_gpu"), bool) and get_field_state(product, "has_dedicated_gpu") == "present":
        return "confirmed_true" if caps["has_dedicated_gpu"] else "confirmed_false"
    gpu = objective_spec(product, "gpu")
    if not gpu:
        return "unknown"
    if re.search(r"\b(?:optional|or)\b|[/|]", gpu, re.I):
        return "unknown"
    if DISCRETE_GPU_TOKENS.search(gpu):
        return "confirmed_true"
    if INTEGRATED_GPU_TOKENS.search(gpu):
        return "confirmed_false"
    return "unknown"


def parse_dimension_pair(raw: Optional[str]) -> Optional[Tuple[int, int]]:
    """Extract (width_px, height_px) from a clean resolution string like '3840 x 2160'."""
    if not isinstance(raw, str):
        return None
    m = DIM_PAIR_RE.search(raw.strip())
    if not m:
        return None
    w, h = int(m.group(1)), int(m.group(2))
    return (w, h) if w > 0 and h > 0 else None


def monitor_pixel_density(product) -> Optional[float]:
    """Compute native monitor PPI from documented resolution_label and size_in."""
    res_label = objective_spec(product, "resolution_label")
    size_in = objective_spec(product, "size_in")
    dims = parse_dimension_pair(res_label)
    if not dims or not size_in:
        return None
    return math.hypot(*dims) / float(size_in)


def smartphone_camera_versatility(product) -> Optional[float]:
    """Score documented rear camera module versatility without equating MP with image quality."""
    cam_label = objective_spec(product, "camera_label")
    if not cam_label:
        return None
    low = cam_label.lower()
    rear_part = low.split("/")[0] if "/" in low else low
    if "rear" in rear_part:
        rear_part = rear_part.split("rear", 1)[1]
    mp_tokens = re.findall(r"\d+(?:\.\d+)?", rear_part)
    lens_count = len(mp_tokens)
    if lens_count <= 0:
        return None
    score = 0.45 if lens_count == 1 else (0.70 if lens_count == 2 else 0.90)
    tele = (product.get("capabilities") or {}).get("has_telephoto")
    if tele is True and get_field_state(product, "has_telephoto") == "present":
        score = min(1.0, score + 0.10)
    return score


def parse_sample_rate_khz(raw: Optional[str]) -> Optional[float]:
    """Extract numeric kHz sample rate from documented microphone sample_rate strings."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*kHz", raw, re.I)
    return float(m.group(1)) if m else None


def gaming_platform_matches(platform_text: Optional[str], target_platform: str) -> Optional[bool]:
    """Check whether a gaming accessory's documented platform supports `target_platform`."""
    if not isinstance(platform_text, str) or not platform_text.strip():
        return None
    low = platform_text.lower()
    target = target_platform.strip().lower()
    if target in ("pc", "windows"):
        return any(tok in low for tok in ("windows", "pc"))
    if target in ("ps5", "playstation"):
        return "ps5" in low or "playstation 5" in low
    if target == "ps4":
        return "ps4" in low
    if target == "xbox":
        return "xbox" in low
    if target == "android":
        return "android" in low
    if target in ("ios", "iphone"):
        return "ios" in low
    if target == "linux":
        return "linux" in low
    if target == "switch":
        return "switch" in low
    return target in low
