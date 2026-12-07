"""Scoped objective inputs used by laptop and smartphone recommendation utility."""

import math
import re

from backend.categories.spec_schemas import get_category_schema
from backend.data.compat import get_field_state, get_spec_or_eval


OBJECTIVE_CATEGORIES = {"laptops", "smartphones"}
RESOLUTION_INPUTS = ("resolution_width_px", "resolution_height_px")
DIMENSION_INPUTS = ("width_mm", "length_mm", "thickness_mm")
OLED_PANEL = re.compile(r"(?:(?:ltpo|ltps)\s+)?(?:oled|p[- ]?oled|(?:super\s+)?amoled|qd[- ]?oled)", re.I)
DEDICATED_MEMORY = re.compile(r"\b([1-9]\d*)\s*GB\s+GDDR\dX?\b", re.I)


def objective_spec(product, field):
    """Read a present, schema-valid objective input through the compatibility view."""
    if get_field_state(product, field) != "present":
        return None
    value = get_spec_or_eval(product, field)
    definition = get_category_schema(product["category"], external=True).field_map()[field]
    if definition.data_type == "str":
        return value.strip() if isinstance(value, str) and value.strip() else None
    if type(value) not in (int, float) or value < definition.min_val or value > definition.max_val:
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
