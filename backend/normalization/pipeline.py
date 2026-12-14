"""
Deterministic Product Normalization & Validation Pipeline (Phase 2.1 — Step 2A).

Reads Excel pilot/catalog workbooks without modifying source files, maps known
headers (preserving unrecognized columns), normalizes category-specific fields,
distinguishes missing vs. not-applicable vs. genuine zero values, detects
duplicates/ambiguities/spec conflicts, and emits structured JSON + Markdown reports.

Important: Successful normalization does NOT constitute factual verification.
All normalized pilot records retain `is_verified = False`, `spec_verification = "unverified"`,
and `offer_verification = "unverified"`.
"""

from collections import defaultdict
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from backend.categories.spec_schemas import get_category_schema
from backend.data.compat import format_product_title
from backend.normalization.parsers import (
    CM_PER_INCH,
    CURRENCY_DEFAULT,
    DECIMAL_GB_PER_TB,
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
from backend.normalization.xlsx_reader import read_xlsx_sheet


HEADER_CANONICAL_MAP: Dict[str, str] = {
    "brand": "brand",
    "manufacturer": "brand",
    "product name": "product_name",
    "model": "product_name",
    "model name": "product_name",
    "category": "category",
    "processor": "processor",
    "cpu": "processor",
    "chipset": "processor",
    "soc": "processor",
    "gpu": "gpu",
    "graphics": "gpu",
    "ram": "ram",
    "memory": "ram",
    "storage": "storage",
    "ssd": "storage",
    "dispaly size in": "display_size",
    "display size in": "display_size",
    "display size cm": "display_size",
    "display size": "display_size",
    "screen size": "display_size",
    "screen size in": "display_size",
    "resolution display type": "resolution",
    "resolution": "resolution",
    "display resolution": "resolution",
    "refresh rate": "refresh_hz",
    "battery": "battery",
    "battery capacity": "battery",
    "camera": "camera",
    "webcam": "camera",
    "price": "price",
    "price inr": "price",
    "retailer listing url": "source_url",
    "retailer url": "source_url",
    "source url": "source_url",
    "product url": "source_url",
    "url": "source_url",
    "data checked": "last_verified",
    "last verified": "last_verified",
    "verification date": "last_verified",
}


def _header_key(header: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", " ", (header or "").lower()).strip()
    return re.sub(r"\s+", " ", cleaned)


def _header_unit_hint(header: str) -> Optional[str]:
    low = (header or "").lower()
    if "(cm)" in low or " cm" in low:
        return "cm"
    if "(in)" in low or "inch" in low:
        return "in"
    return None


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def _extract_model_code(product_name: str) -> Optional[str]:
    """Identify an explicit OEM SKU/model code if present in the product title."""
    # Examples: 15IRH11, 15-fb3385AX, AN516-74G1, SM-S928B, A3296, etc.
    patterns = (
        r"\b\d{2}[A-Z]{2,5}\d{2,3}\b",
        r"\b\d{2}-[a-z0-9]{5,}\b",
        r"\b[A-Z]{1,4}\d{2,4}-[A-Z0-9]{2,}\b",
        r"\bSM-[A-Z0-9]+\b",
    )
    for pat in patterns:
        m = re.search(pat, product_name or "", flags=re.IGNORECASE)
        if m:
            return m.group(0)
    return None


def _finding(severity: str, field: str, code: str, message: str) -> Dict[str, str]:
    return {
        "severity": severity,  # "error" | "warning" | "info"
        "field": field,
        "code": code,
        "message": message,
    }


def _sync_validation_and_readiness(record: Dict[str, Any]) -> None:
    """Recompute counts, disposition, and strict production-readiness blockers."""
    val = record["validation"]
    findings = val["findings"]
    error_count = sum(1 for f in findings if f["severity"] == "error")
    warning_count = sum(1 for f in findings if f["severity"] == "warning")
    info_count = sum(1 for f in findings if f["severity"] == "info")

    if error_count > 0:
        norm_status = "normalized_with_errors"
    elif warning_count > 0:
        norm_status = "normalized_with_warnings"
    else:
        norm_status = "normalized_clean"

    has_blocking_errors = error_count > 0
    blockers: List[str] = []
    if has_blocking_errors:
        blockers.append("validation_errors_present")
    blockers.extend(["unverified_specifications", "unverified_offer_or_price"])
    if record["pricing_and_source"].get("last_verified") is None:
        blockers.append("missing_verification_date")

    val["status"] = norm_status
    val["error_count"] = error_count
    val["warning_count"] = warning_count
    val["info_count"] = info_count
    val["has_blocking_errors"] = has_blocking_errors
    val["passes_schema_validation"] = not has_blocking_errors
    val["is_production_ready"] = False
    val["ingestion_disposition"] = "blocked_errors" if has_blocking_errors else "staged_unverified_needs_review"

    trust = record["trust"]
    trust["is_verified"] = False
    trust["is_production_ready"] = False
    trust["production_blockers"] = blockers


def _detect_spec_conflicts(
    category_id: str,
    brand: str,
    product_name: str,
    specs: Dict[str, Any],
    url_info: Dict[str, Any],
) -> List[Dict[str, str]]:
    """Detect suspected mismatches between product title, specs, and source URL hints."""
    findings: List[Dict[str, str]] = []
    url = (url_info.get("url") or "").lower()
    hints = url_info.get("url_slug_hints") or {}
    name_low = (product_name or "").lower()

    # 1. URL model slug vs stated product name suspected mismatches
    model_hint = hints.get("model_slug_hint")
    if model_hint == "Nitro 5" and "nitro v" in name_low:
        findings.append(_finding(
            "warning",
            "product_name",
            "potential_spec_conflict",
            f"Suspected model mismatch (unverified): Product Name {product_name!r} differs from URL slug 'acer-nitro-5' (SKU hint {hints.get('sku_hint')}); manual verification required.",
        ))
    if model_hint == "iPhone 18 Pro" and "pro max" in name_low:
        findings.append(_finding(
            "warning",
            "source_url",
            "potential_spec_conflict",
            f"Suspected variant mismatch (unverified): Product Name {product_name!r} references 'Pro Max', whereas source URL points to '/in/iphone-18-pro/'; verify intended SKU.",
        ))

    # 2. URL screen size vs parsed resolution/display size
    slug_in = hints.get("screen_in_slug")
    if slug_in and specs.get("display_size_in") is not None:
        if abs(float(specs["display_size_in"]) - float(slug_in)) >= 1.0:
            findings.append(_finding(
                "warning",
                "display_size",
                "potential_spec_conflict",
                f"Suspected size mismatch (unverified): parsed display size {specs['display_size_in']}\" differs from URL slug '{slug_in}-inch'; manual verification required.",
            ))
    if slug_in == 16 and specs.get("resolution_label") == "3024x1964":
        findings.append(_finding(
            "warning",
            "resolution",
            "potential_spec_conflict",
            "Suspected configuration mismatch (unverified): URL slug mentions '16-inch', whereas 3024x1964 may correspond to a different screen-size variant; verify exact SKU.",
        ))

    # 3. URL model year vs processor generation heuristic check
    year_slug = hints.get("year_slug")
    proc_low = (specs.get("processor") or "").lower()
    if year_slug and year_slug <= 2022 and any(tok in proc_low for tok in ("7435hs", "7445hs", "8840", "14650", "core ultra", "m4", "m5")):
        findings.append(_finding(
            "warning",
            "processor",
            "potential_spec_conflict",
            f"Suspected year/processor mismatch (unverified heuristic): URL slug includes year {year_slug} ({url}), which may not align with processor {specs.get('processor')!r}; verify exact listing.",
        ))

    # 4. URL RAM / storage slug hints vs parsed RAM / storage
    m_ram_url = re.search(r"(?:^|[-_&=%])(\d+)[-\s]?gb-(?:memory|ram)|capacity=(\d+)(?:%2b|\+)\d+", url)
    if m_ram_url and specs.get("ram_gb") is not None:
        url_ram = int(m_ram_url.group(1) or m_ram_url.group(2))
        if url_ram != specs["ram_gb"]:
            findings.append(_finding(
                "warning",
                "ram",
                "potential_spec_conflict",
                f"Suspected RAM mismatch (unverified): parsed RAM ({specs['ram_gb']} GB) differs from URL parameter ({url_ram} GB); verify exact SKU.",
            ))

    m_st_url = re.search(
        r"(\d+)tb-(?:ssd|storage)|(\d{3,4})gb-(?:ssd|storage)|capacity=\d+(?:%2b|\+)(\d+)gb",
        url,
    )
    if m_st_url and specs.get("storage_gb") is not None:
        url_st = (
            int(m_st_url.group(1)) * DECIMAL_GB_PER_TB
            if m_st_url.group(1)
            else int(m_st_url.group(2) or m_st_url.group(3))
        )
        if url_st != specs["storage_gb"]:
            findings.append(_finding(
                "warning",
                "storage",
                "potential_spec_conflict",
                f"Suspected storage mismatch (unverified): parsed storage ({specs['storage_gb']} GB) differs from URL parameter ({url_st} GB); verify exact SKU.",
            ))

    # 5. Category sanity range checks against schema bounds
    schema = get_category_schema(category_id)
    for key, sdef in schema.field_map().items():
        val = specs.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            if sdef.min_val is not None and val < sdef.min_val:
                findings.append(_finding(
                    "warning",
                    key,
                    "below_expected_range",
                    f"{sdef.label} value {val} is below expected {category_id} minimum ({sdef.min_val}).",
                ))
            if sdef.max_val is not None and val > sdef.max_val:
                findings.append(_finding(
                    "warning",
                    key,
                    "above_expected_range",
                    f"{sdef.label} value {val} exceeds expected {category_id} maximum ({sdef.max_val}).",
                ))

    return findings


def normalize_row(
    raw_cells: Dict[str, Any],
    row_number: int,
    file_name: str,
    sheet_name: str,
    hyperlinks: Optional[Dict[str, str]] = None,
    missing_formula_cache: Optional[Dict[str, str]] = None,
    formula_errors: Optional[Dict[str, str]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """
    Normalize a single source row deterministically.
    Returns `(normalized_record, rejected_record)` — exactly one is non-None.
    """
    hyperlinks = hyperlinks or {}
    missing_formula_cache = missing_formula_cache or {}
    formula_errors = formula_errors or {}
    mapped_raw: Dict[str, Any] = {}
    source_column_map: Dict[str, str] = {}
    unrecognized_fields: Dict[str, Any] = {}
    header_unit_hints: Dict[str, Optional[str]] = {}
    declared_url_role: Optional[str] = None

    for orig_hdr, raw_val in raw_cells.items():
        h_norm = _header_key(orig_hdr)
        canonical = HEADER_CANONICAL_MAP.get(h_norm)
        if canonical:
            source_column_map[orig_hdr] = canonical
            # Prefer explicit cell hyperlink target if text is missing or abbreviated
            effective_val = raw_val
            if canonical == "source_url" and orig_hdr in hyperlinks:
                if effective_val is None or not str(effective_val).strip().startswith("http"):
                    effective_val = hyperlinks[orig_hdr]
                declared_url_role = "retailer_listing_url" if "retailer" in h_norm else "source_url"
            elif canonical == "source_url":
                declared_url_role = "retailer_listing_url" if "retailer" in h_norm else "source_url"
            mapped_raw[canonical] = effective_val
            if canonical == "display_size":
                header_unit_hints["display_size"] = _header_unit_hint(orig_hdr)
        else:
            if raw_val is not None and str(raw_val).strip() != "":
                unrecognized_fields[orig_hdr] = raw_val

    findings: List[Dict[str, str]] = []
    if unrecognized_fields:
        findings.append(_finding(
            "info",
            "_headers",
            "unrecognized_fields_retained",
            f"Retained unrecognized source fields: {', '.join(sorted(unrecognized_fields.keys()))}",
        ))
    for orig_hdr, formula_expr in sorted(missing_formula_cache.items()):
        target_field = HEADER_CANONICAL_MAP.get(_header_key(orig_hdr), orig_hdr)
        findings.append(_finding(
            "warning",
            target_field,
            "missing_cached_formula_value",
            f"Cell {orig_hdr!r} contains formula '={formula_expr}' without a cached value; retained as null rather than evaluating formulas.",
        ))
    for orig_hdr, err_val in sorted(formula_errors.items()):
        target_field = HEADER_CANONICAL_MAP.get(_header_key(orig_hdr), orig_hdr)
        findings.append(_finding(
            "error",
            target_field,
            "excel_formula_error",
            f"Cell {orig_hdr!r} holds cached Excel formula error {err_val!r}; treated as invalid.",
        ))

    brand_res = normalize_brand(mapped_raw.get("brand"))
    cat_res = normalize_category(mapped_raw.get("category"))
    raw_name = mapped_raw.get("product_name")
    model_name = re.sub(r"\s+", " ", str(raw_name)).strip() if raw_name is not None and str(raw_name).strip() else None

    # Reject row only if fundamental structural identity cannot be established
    rejection_reasons: List[str] = []
    if not brand_res["value"]:
        rejection_reasons.append("Missing Brand")
    if not model_name:
        rejection_reasons.append("Missing Product Name")
    if cat_res["status"] == "missing":
        rejection_reasons.append("Missing Category")
    elif cat_res["status"] == "invalid":
        rejection_reasons.append(f"Unsupported Category {mapped_raw.get('category')!r}")

    if rejection_reasons:
        return None, {
            "row_number": row_number,
            "sheet": sheet_name,
            "rejection_reasons": rejection_reasons,
            "raw_row": raw_cells,
        }

    category_id: str = cat_res["value"]
    brand: str = brand_res["value"]
    assert model_name is not None

    if brand_res["normalized"]:
        findings.append(_finding("info", "brand", "brand_normalized", f"Normalized brand {brand_res['raw']!r} -> {brand!r}."))
    if cat_res["normalized"]:
        findings.append(_finding("info", "category", "category_normalized", f"Normalized category {cat_res['raw']!r} -> {category_id!r}."))

    schema = get_category_schema(category_id)
    specs: Dict[str, Any] = {}
    field_states: Dict[str, str] = {}

    # Parse objective fields
    proc_res = clean_processor_text(mapped_raw.get("processor"))
    specs["processor"] = proc_res["value"]
    field_states["processor"] = schema.classify_value(
        "processor",
        proc_res["value"],
        parse_failed=(proc_res["status"] == "invalid"),
    )

    gpu_res = clean_gpu_text(mapped_raw.get("gpu"))
    specs["gpu"] = gpu_res["value"]
    field_states["gpu"] = schema.classify_value(
        "gpu",
        gpu_res["value"],
        parse_failed=(gpu_res["status"] == "invalid"),
    )
    if category_id == "smartphones":
        # Integrated SoC GPU may be unreported/unknown (missing); discrete GPU is genuinely N/A.
        field_states["discrete_gpu"] = "not_applicable"
        if gpu_res["status"] == "missing":
            findings.append(_finding(
                "info",
                "gpu",
                "unreported_integrated_gpu",
                "Smartphone integrated SoC GPU is unreported/unknown in source (only chipset was provided); discrete GPU is not applicable.",
            ))

    ram_res = parse_ram(mapped_raw.get("ram"))
    for iss in ram_res["issues"]:
        findings.append(_finding(iss["severity"], "ram", iss["code"], iss["message"]))
    specs["ram_gb"] = ram_res["capacity_gb"]
    specs["ram_type"] = ram_res["memory_type"]
    specs["ram_expandable_max_gb"] = ram_res["expandable_max_gb"]
    field_states["ram_gb"] = schema.classify_value("ram_gb", ram_res["capacity_gb"], parse_failed=(ram_res["status"] == "invalid"))
    field_states["ram_type"] = schema.classify_value("ram_type", ram_res["memory_type"])
    field_states["ram_expandable_max_gb"] = schema.classify_value("ram_expandable_max_gb", ram_res["expandable_max_gb"])
    if ram_res["expandable_max_gb"] is not None:
        findings.append(_finding(
            "warning",
            "ram",
            "ambiguous_configuration",
            f"RAM cell mixes base capacity ({ram_res['capacity_gb']} GB) with expandability ({ram_res['expandable_max_gb']} GB); verify SKU base memory.",
        ))

    st_res = parse_storage(mapped_raw.get("storage"))
    for iss in st_res["issues"]:
        findings.append(_finding(iss["severity"], "storage", iss["code"], iss["message"]))
    specs["storage_gb"] = st_res["capacity_gb"]
    specs["storage_tb_advertised"] = st_res["advertised_tb"]
    specs["storage_type"] = st_res["storage_type"]
    specs["storage_expandable_max_gb"] = st_res["expandable_max_gb"]
    field_states["storage_gb"] = schema.classify_value("storage_gb", st_res["capacity_gb"], parse_failed=(st_res["status"] == "invalid"))
    field_states["storage_tb_advertised"] = schema.classify_value("storage_tb_advertised", st_res["advertised_tb"])
    field_states["storage_type"] = schema.classify_value("storage_type", st_res["storage_type"])
    field_states["storage_expandable_max_gb"] = schema.classify_value("storage_expandable_max_gb", st_res["expandable_max_gb"])

    disp_res = parse_display_size(mapped_raw.get("display_size"), header_hint_unit=header_unit_hints.get("display_size"))
    for iss in disp_res["issues"]:
        findings.append(_finding(iss["severity"], "display_size", iss["code"], iss["message"]))
    specs["display_size_in"] = disp_res["display_size_in"]
    specs["display_size_cm"] = disp_res["display_size_cm"]
    field_states["display_size_in"] = schema.classify_value("display_size_in", disp_res["display_size_in"], parse_failed=(disp_res["status"] == "invalid"))
    field_states["display_size_cm"] = schema.classify_value("display_size_cm", disp_res["display_size_cm"])

    res_parsed = parse_display_resolution(mapped_raw.get("resolution"))
    for iss in res_parsed["issues"]:
        findings.append(_finding(iss["severity"], "resolution", iss["code"], iss["message"]))
    specs["resolution_width_px"] = res_parsed["width_px"]
    specs["resolution_height_px"] = res_parsed["height_px"]
    specs["resolution_label"] = res_parsed["resolution_label"]
    specs["display_panel_or_finish"] = res_parsed["display_panel_or_finish"]
    specs["display_marketing_tier"] = res_parsed["marketing_tier"]
    res_failed = res_parsed["status"] == "invalid"
    field_states["resolution_width_px"] = schema.classify_value("resolution_width_px", res_parsed["width_px"], parse_failed=res_failed)
    field_states["resolution_height_px"] = schema.classify_value("resolution_height_px", res_parsed["height_px"], parse_failed=res_failed)
    field_states["resolution_label"] = schema.classify_value("resolution_label", res_parsed["resolution_label"], parse_failed=res_failed)
    field_states["display_panel_or_finish"] = schema.classify_value("display_panel_or_finish", res_parsed["display_panel_or_finish"])

    hz_res = parse_refresh_rate(mapped_raw.get("refresh_hz"))
    for iss in hz_res["issues"]:
        findings.append(_finding(iss["severity"], "refresh_hz", iss["code"], iss["message"]))
    specs["refresh_hz"] = hz_res["refresh_hz"]
    field_states["refresh_hz"] = schema.classify_value("refresh_hz", hz_res["refresh_hz"], parse_failed=(hz_res["status"] == "invalid"))

    bat_res = parse_battery(mapped_raw.get("battery"))
    for iss in bat_res["issues"]:
        findings.append(_finding(iss["severity"], "battery", iss["code"], iss["message"]))
    specs["battery_wh"] = bat_res["battery_wh"]
    specs["battery_mah"] = bat_res["battery_mah"]
    field_states["battery_wh"] = schema.classify_value("battery_wh", bat_res["battery_wh"], parse_failed=(bat_res["status"] == "invalid" and category_id == "laptops"))
    field_states["battery_mah"] = schema.classify_value("battery_mah", bat_res["battery_mah"], parse_failed=(bat_res["status"] == "invalid" and category_id == "smartphones"))
    if category_id == "laptops" and bat_res["battery_mah"] is not None:
        findings.append(_finding("warning", "battery", "unexpected_battery_unit", "Laptop battery given in mAh instead of Wh; retained in battery_mah without converting."))
    if category_id == "smartphones" and bat_res["battery_wh"] is not None:
        findings.append(_finding("warning", "battery", "unexpected_battery_unit", "Smartphone battery given in Wh instead of mAh; retained in battery_wh without converting."))

    cam_raw = clean_processor_text(mapped_raw.get("camera"))
    if category_id == "laptops":
        specs["webcam_label"] = cam_raw["value"]
        specs["camera_label"] = None
        field_states["webcam_label"] = schema.classify_value("webcam_label", cam_raw["value"])
        field_states["camera_label"] = "not_applicable"
    elif category_id == "smartphones":
        specs["camera_label"] = cam_raw["value"]
        specs["webcam_label"] = None
        field_states["camera_label"] = schema.classify_value("camera_label", cam_raw["value"])
        field_states["webcam_label"] = "not_applicable"

    # Price, URL & Verification date
    price_res = parse_inr_price(mapped_raw.get("price"))
    for iss in price_res["issues"]:
        findings.append(_finding(iss["severity"], "price", iss["code"], iss["message"]))
    if price_res["status"] == "missing":
        findings.append(_finding("error", "price", "missing_price", "Missing reference/listing price."))

    url_res = classify_and_validate_url(mapped_raw.get("source_url"), declared_column_role=declared_url_role)
    for iss in url_res["issues"]:
        findings.append(_finding(iss["severity"], "source_url", iss["code"], iss["message"]))
    if url_res["status"] == "missing":
        findings.append(_finding("warning", "source_url", "missing_source_url", "Missing source URL."))

    date_res = parse_verification_date(mapped_raw.get("last_verified"))
    for iss in date_res["issues"]:
        findings.append(_finding(iss["severity"], "last_verified", iss["code"], iss["message"]))
    if date_res["status"] == "missing":
        findings.append(_finding(
            "warning",
            "last_verified",
            "missing_verification_date",
            "Verification date ('Data checked') is blank; record remains unverified.",
        ))

    # Required category specs check (missing only; invalid already emitted parse error)
    _res_keys = ("resolution_width_px", "resolution_height_px", "resolution_label")
    req_keys = schema.required_keys()
    if all(k in req_keys and field_states.get(k) == "missing" for k in _res_keys):
        findings.append(_finding(
            "error",
            "resolution",
            "missing_required_spec",
            f"Missing required {category_id} specification: resolution.",
        ))
        skip_res_missing = set(_res_keys)
    else:
        skip_res_missing = set()

    for req_key in req_keys:
        if req_key in skip_res_missing:
            continue
        if field_states.get(req_key) == "missing":
            findings.append(_finding(
                "error",
                req_key,
                "missing_required_spec",
                f"Missing required {category_id} specification: {req_key}.",
            ))

    # Exact model number & product configuration ambiguity checks
    model_code = _extract_model_code(model_name)
    if not model_code:
        url_sku = (url_res.get("url_slug_hints") or {}).get("sku_hint")
        msg = (
            f"Product Name {model_name!r} lacks an exact OEM model/SKU code"
            + (f" (URL hints {url_sku}, not verified in Product Name)." if url_sku else ".")
        )
        findings.append(_finding("warning", "product_name", "missing_exact_model_number", msg))

    if specs.get("ram_type") is None and specs.get("ram_gb") is not None:
        findings.append(_finding("info", "ram", "unspecified_ram_type", "Memory generation/type (e.g. DDR5, LPDDR5X) not specified in source."))
    if specs.get("storage_type") is None and specs.get("storage_gb") is not None:
        findings.append(_finding("info", "storage", "unspecified_storage_type", "Storage type (e.g. PCIe SSD, UFS 4.0) not specified in source."))

    # Intra-row conflict checks (title vs specs vs URL hints)
    findings.extend(_detect_spec_conflicts(category_id, brand, model_name, specs, url_res))

    cat_prefix = "lap" if category_id == "laptops" else "ph" if category_id == "smartphones" else category_id[:3]
    candidate_id = f"pilot-{cat_prefix}-{_slugify(brand)}-{_slugify(model_name)}"

    record = {
        "source_meta": {
            "file": os.path.basename(file_name),
            "sheet": sheet_name,
            "row_number": row_number,
            "source_column_map": source_column_map,
            "raw_row": raw_cells,
        },
        "identity": {
            "candidate_id": candidate_id,
            "category": category_id,
            "brand": brand,
            "model_name": model_name,
            "model_code": model_code,
            "full_name": format_product_title(brand, model_name),
        },
        "specs": specs,
        "spec_field_states": field_states,
        "editorial_metrics": {},
        "pricing_and_source": {
            "reference_price_inr": price_res["amount_inr"],
            "currency": price_res["currency"] or CURRENCY_DEFAULT,
            "source_url": url_res["url"],
            "url_domain": url_res["domain"],
            "source_classification": url_res["source_classification"],
            "declared_column_role": url_res["declared_column_role"],
            "role_mismatch": url_res["role_mismatch"],
            "is_exact_variant_url": url_res["is_exact_variant_url"],
            "is_product_family_url": url_res["is_product_family_url"],
            "last_verified": date_res["iso_date"],
        },
        "trust": {
            "data_origin": "external",
            "pilot_import": True,
            "lifecycle_status": "unknown",
            "spec_verification": "unverified",
            "offer_verification": "unverified",
            "is_verified": False,
            "is_production_ready": False,
            "normalized_only": True,
            "production_blockers": [],
        },
        "unrecognized_fields": unrecognized_fields,
        "validation": {
            "status": "normalized_clean",
            "passes_schema_validation": True,
            "has_blocking_errors": False,
            "is_production_ready": False,
            "ingestion_disposition": "staged_unverified_needs_review",
            "error_count": 0,
            "warning_count": 0,
            "info_count": 0,
            "findings": findings,
        },
    }
    _sync_validation_and_readiness(record)
    return record, None


def _run_cross_row_checks(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Detect exact duplicates and same-model near-duplicates across rows."""
    cross_findings: List[Dict[str, Any]] = []

    by_exact_fp: Dict[Tuple[Any, ...], List[Dict[str, Any]]] = defaultdict(list)
    by_family: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = defaultdict(list)

    for rec in records:
        ident = rec["identity"]
        specs = rec["specs"]
        exact_fp = (
            ident["category"],
            ident["brand"].lower(),
            re.sub(r"\s+", " ", ident["model_name"].lower()),
            specs.get("processor"),
            specs.get("ram_gb"),
            specs.get("storage_gb"),
            specs.get("display_size_in"),
        )
        by_exact_fp[exact_fp].append(rec)

        family_key = (ident["category"], ident["brand"].lower(), re.sub(r"\s+", " ", ident["model_name"].lower()))
        by_family[family_key].append(rec)

    for fp, grp in by_exact_fp.items():
        if len(grp) > 1:
            rows = [r["source_meta"]["row_number"] for r in grp]
            msg = f"Exact duplicate product configuration detected across rows {rows} ({grp[0]['identity']['full_name']})."
            cross_findings.append({"severity": "error", "code": "duplicate_record", "rows": rows, "message": msg})
            for rec in grp:
                rec["validation"]["findings"].append(_finding("error", "_record", "duplicate_record", msg))
                _sync_validation_and_readiness(rec)

    for fkey, grp in by_family.items():
        if len(grp) > 1:
            rows = [r["source_meta"]["row_number"] for r in grp]
            # Only emit near-duplicate warning if not already flagged as identical exact duplicate
            if len({(r["specs"].get("ram_gb"), r["specs"].get("storage_gb"), r["specs"].get("processor")) for r in grp}) > 1:
                msg = f"Multiple configurations share brand/model name across rows {rows} ({grp[0]['identity']['full_name']}); verify distinct SKUs."
                cross_findings.append({"severity": "warning", "code": "near_duplicate_variant", "rows": rows, "message": msg})
                for rec in grp:
                    rec["validation"]["findings"].append(_finding("warning", "_record", "near_duplicate_variant", msg))
                    _sync_validation_and_readiness(rec)

    return cross_findings


def normalize_workbook(xlsx_path: str, sheet_name: Optional[str] = None) -> Dict[str, Any]:
    """Run deterministic normalization and validation across an entire Excel sheet."""
    sheet = read_xlsx_sheet(xlsx_path, sheet_name=sheet_name)
    products: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []

    for row in sheet.rows:
        rec, rej = normalize_row(
            raw_cells=row["cells"],
            row_number=row["row_number"],
            file_name=xlsx_path,
            sheet_name=sheet.sheet_name,
            hyperlinks=row.get("hyperlinks"),
            missing_formula_cache=row.get("missing_formula_cache"),
            formula_errors=row.get("formula_errors"),
        )
        if rec is not None:
            products.append(rec)
        if rej is not None:
            rejected.append(rej)

    cross_findings = _run_cross_row_checks(products)

    unrecognized_headers = [
        h for h in sheet.headers if _header_key(h) not in HEADER_CANONICAL_MAP
    ]
    header_mapping = {
        h: HEADER_CANONICAL_MAP.get(_header_key(h), "UNRECOGNIZED")
        for h in sheet.headers
    }

    flagged_count = sum(
        1 for p in products if p["validation"]["error_count"] > 0 or p["validation"]["warning_count"] > 0
    )
    clean_count = sum(1 for p in products if p["validation"]["status"] == "normalized_clean")
    with_errors_count = sum(1 for p in products if p["validation"]["status"] == "normalized_with_errors")
    with_warnings_count = sum(1 for p in products if p["validation"]["status"] == "normalized_with_warnings")

    total_errors = sum(p["validation"]["error_count"] for p in products)
    total_warnings = sum(p["validation"]["warning_count"] for p in products)
    total_info = sum(p["validation"]["info_count"] for p in products)

    summary = {
        "source_file": os.path.basename(xlsx_path),
        "sheet_name": sheet.sheet_name,
        "headers_detected": sheet.headers,
        "header_mapping": header_mapping,
        "unrecognized_columns": unrecognized_headers,
        "unit_conventions": {
            "storage": f"Decimal SI standard: 1 TB = {DECIMAL_GB_PER_TB} GB (never assumed 1024 GiB)",
            "display_size": f"Exact international inch: 1 inch = {CM_PER_INCH} cm (rounded to 2 decimals)",
            "battery": "Strictly separated into battery_wh (Wh) and battery_mah (mAh); no cross-conversion without voltage",
            "currency": "INR integer rupees",
        },
        "counts": {
            "total_rows_processed": len(sheet.rows),
            "successfully_normalized": len(products),
            "normalized_clean": clean_count,
            "normalized_with_warnings": with_warnings_count,
            "normalized_with_errors": with_errors_count,
            "flagged_records": flagged_count,
            "rejected_records": len(rejected),
            "blocked_with_errors": with_errors_count + len(rejected),
            "production_ready_records": 0,
            "total_errors": total_errors,
            "total_warnings": total_warnings,
            "total_info": total_info,
        },
        "verification_disclaimer": (
            "Normalization formats raw source cells deterministically without performing "
            "independent factual verification. Suspected specification conflicts are "
            "automated heuristic cross-checks requiring manual review, not verified "
            "factual determinations. All records remain `is_verified: false` and "
            "`is_production_ready: false`."
        ),
    }

    validation_report = {
        "summary": summary,
        "cross_row_findings": cross_findings,
        "per_row_reports": [
            {
                "row_number": p["source_meta"]["row_number"],
                "candidate_id": p["identity"]["candidate_id"],
                "category": p["identity"]["category"],
                "brand": p["identity"]["brand"],
                "model_name": p["identity"]["model_name"],
                "status": p["validation"]["status"],
                "passes_schema_validation": p["validation"]["passes_schema_validation"],
                "has_blocking_errors": p["validation"]["has_blocking_errors"],
                "is_production_ready": p["trust"]["is_production_ready"],
                "ingestion_disposition": p["validation"]["ingestion_disposition"],
                "error_count": p["validation"]["error_count"],
                "warning_count": p["validation"]["warning_count"],
                "info_count": p["validation"]["info_count"],
                "findings": p["validation"]["findings"],
            }
            for p in products
        ],
        "rejected_records": rejected,
    }

    normalized_payload = {
        "schema_version": "step2a_v1",
        "summary": summary,
        "products": products,
        "rejected_records": rejected,
    }

    return {
        "normalized_products": normalized_payload,
        "validation_report": validation_report,
    }


def render_validation_markdown(report: Dict[str, Any]) -> str:
    s = report["summary"]
    c = s["counts"]
    lines: List[str] = [
        "# TechWisee Pilot Dataset Validation Report",
        "",
        f"- **Source file:** `{s['source_file']}` (sheet `{s['sheet_name']}`)",
        f"- **Verification disclaimer:** {s['verification_disclaimer']}",
        "",
        "## Processing Summary",
        "",
        "| Metric | Count |",
        "|---|---:|",
        f"| Rows processed | {c['total_rows_processed']} |",
        f"| Successfully normalized (accepted) | {c['successfully_normalized']} |",
        f"| Normalized clean | {c['normalized_clean']} |",
        f"| Normalized with warnings | {c['normalized_with_warnings']} |",
        f"| Normalized with errors (partial/invalid cells) | {c['normalized_with_errors']} |",
        f"| Total flagged records | {c['flagged_records']} |",
        f"| Rejected records | {c['rejected_records']} |",
        f"| Blocked by validation errors | {c['blocked_with_errors']} |",
        f"| Production-ready records | {c['production_ready_records']} |",
        f"| Errors / Warnings / Info | {c['total_errors']} / {c['total_warnings']} / {c['total_info']} |",
        "",
        "## Detected Columns & Mapping",
        "",
        "| Original Header | Canonical Target |",
        "|---|---|",
    ]
    for orig, target in s["header_mapping"].items():
        lines.append(f"| `{orig}` | `{target}` |")

    lines.extend([
        "",
        "## Unit & Modeling Conventions",
        "",
        f"- **Storage:** {s['unit_conventions']['storage']}",
        f"- **Display size:** {s['unit_conventions']['display_size']}",
        f"- **Battery:** {s['unit_conventions']['battery']}",
        f"- **Currency:** {s['unit_conventions']['currency']}",
        "",
        "## Per-Row Validation Overview",
        "",
        "| Row | Category | Brand | Model | Status | Errors | Warnings | Info |",
        "|---:|---|---|---|---|---:|---:|---:|",
    ])
    for row in report["per_row_reports"]:
        lines.append(
            f"| {row['row_number']} | `{row['category']}` | {row['brand']} | {row['model_name']} | "
            f"`{row['status']}` | {row['error_count']} | {row['warning_count']} | {row['info_count']} |"
        )

    lines.extend(["", "## Detailed Findings by Row", ""])
    for row in report["per_row_reports"]:
        lines.append(f"### Row {row['row_number']}: {row['brand']} {row['model_name']} (`{row['category']}` — `{row['status']}`)")
        lines.append("")
        for f in row["findings"]:
            lines.append(f"- **[{f['severity'].upper()}]** `{f['field']}` (`{f['code']}`): {f['message']}")
        lines.append("")

    if report["cross_row_findings"]:
        lines.extend(["## Cross-Row Findings", ""])
        for cf in report["cross_row_findings"]:
            lines.append(f"- **[{cf['severity'].upper()}]** `{cf['code']}` (rows {cf['rows']}): {cf['message']}")
        lines.append("")

    if report["rejected_records"]:
        lines.extend(["## Rejected Records", ""])
        for rej in report["rejected_records"]:
            lines.append(f"- Row {rej['row_number']}: {', '.join(rej['rejection_reasons'])}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def write_pilot_outputs(result: Dict[str, Any], output_dir: str) -> Dict[str, str]:
    """Write normalized_products.json, validation_report.json, and validation_report.md."""
    os.makedirs(output_dir, exist_ok=True)
    norm_path = os.path.join(output_dir, "normalized_products.json")
    rep_json_path = os.path.join(output_dir, "validation_report.json")
    rep_md_path = os.path.join(output_dir, "validation_report.md")

    with open(norm_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(result["normalized_products"], fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    with open(rep_json_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(result["validation_report"], fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    with open(rep_md_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_validation_markdown(result["validation_report"]))

    return {
        "normalized_products": norm_path,
        "validation_report_json": rep_json_path,
        "validation_report_md": rep_md_path,
    }
