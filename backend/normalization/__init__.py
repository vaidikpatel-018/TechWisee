"""TechWisee reusable product normalization, Excel import, and validation package."""

from backend.normalization.parsers import (
    CURRENCY_DEFAULT,
    DECIMAL_GB_PER_TB,
    MM_PER_INCH,
    CM_PER_INCH,
    classify_and_validate_url,
    clean_gpu_text,
    clean_processor_text,
    normalize_brand,
    normalize_category,
    parse_battery,
    parse_display_resolution,
    parse_display_size,
    parse_inr_price,
    parse_ram,
    parse_refresh_rate,
    parse_storage,
    parse_verification_date,
)
from backend.normalization.pipeline import normalize_workbook, write_pilot_outputs
from backend.normalization.xlsx_reader import WorkbookReadError, list_xlsx_sheets

__all__ = [
    "CURRENCY_DEFAULT",
    "DECIMAL_GB_PER_TB",
    "CM_PER_INCH",
    "MM_PER_INCH",
    "WorkbookReadError",
    "classify_and_validate_url",
    "clean_gpu_text",
    "clean_processor_text",
    "list_xlsx_sheets",
    "normalize_brand",
    "normalize_category",
    "normalize_workbook",
    "parse_battery",
    "parse_display_resolution",
    "parse_display_size",
    "parse_inr_price",
    "parse_ram",
    "parse_refresh_rate",
    "parse_storage",
    "parse_verification_date",
    "write_pilot_outputs",
]
