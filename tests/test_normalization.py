import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from xml.sax.saxutils import escape
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.categories.registry import CATEGORIES
from backend.categories.spec_schemas import (
    CATEGORY_SPEC_SCHEMAS,
    EDITORIAL_SCORE_FIELDS,
    get_category_schema,
)
from backend.normalization.cli import main as cli_main
from backend.normalization.parsers import (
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
from backend.normalization.pipeline import _run_cross_row_checks, normalize_row, normalize_workbook
from backend.normalization.xlsx_reader import WorkbookReadError, list_xlsx_sheets, read_xlsx_sheet


def _col_letter(idx: int) -> str:
    res = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _build_synthetic_xlsx(
    xlsx_path: str,
    sheets: dict,
    use_leading_slash_targets: bool = False,
) -> None:
    """
    Create a self-contained OOXML .xlsx file for tests without depending on local files.
    Each cell can be:
      - None (omitted)
      - dict {"formula": "...", "cached": ..., "type": "n"|"str"|"b"|"e"|None}
      - str / int / float
    """
    sheet_entries = list(sheets.items())
    rel_items = []
    wb_sheet_tags = []
    content_overrides = [
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
    ]

    with zipfile.ZipFile(xlsx_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i, (sheet_name, rows_spec) in enumerate(sheet_entries, start=1):
            rid = f"rId{i}"
            target_rel = f"/xl/worksheets/sheet{i}.xml" if use_leading_slash_targets else f"worksheets/sheet{i}.xml"
            wb_sheet_tags.append(f'<sheet name="{escape(sheet_name)}" sheetId="{i}" r:id="{rid}"/>')
            rel_items.append(
                f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="{target_rel}"/>'
            )
            content_overrides.append(
                f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )

            row_xml_parts = []
            for r_idx, row_cells in enumerate(rows_spec, start=1):
                c_parts = []
                for c_idx, val in enumerate(row_cells):
                    if val is None:
                        continue
                    ref = f"{_col_letter(c_idx)}{r_idx}"
                    if isinstance(val, dict):
                        formula = escape(str(val.get("formula", "")))
                        cached = val.get("cached")
                        ctype = val.get("type")
                        t_attr = f' t="{ctype}"' if ctype else ""
                        f_tag = f"<f>{formula}</f>" if formula else ""
                        v_tag = f"<v>{escape(str(cached))}</v>" if cached is not None else ""
                        c_parts.append(f'<c r="{ref}"{t_attr}>{f_tag}{v_tag}</c>')
                    elif isinstance(val, bool):
                        c_parts.append(f'<c r="{ref}" t="b"><v>{"1" if val else "0"}</v></c>')
                    elif isinstance(val, (int, float)):
                        c_parts.append(f'<c r="{ref}" t="n"><v>{val}</v></c>')
                    else:
                        c_parts.append(
                            f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(val))}</t></is></c>'
                        )
                row_xml_parts.append(f'<row r="{r_idx}">{"".join(c_parts)}</row>')

            sheet_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                f'<sheetData>{"".join(row_xml_parts)}</sheetData>'
                '</worksheet>'
            )
            zf.writestr(f"xl/worksheets/sheet{i}.xml", sheet_xml)

        wb_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets>{"".join(wb_sheet_tags)}</sheets>'
            '</workbook>'
        )
        rels_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'{"".join(rel_items)}'
            '</Relationships>'
        )
        root_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>'
        )
        content_types = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'{"".join(content_overrides)}'
            '</Types>'
        )
        zf.writestr("xl/workbook.xml", wb_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", rels_xml)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("[Content_Types].xml", content_types)


class NormalizationUnitTests(unittest.TestCase):
    def test_category_schemas_cover_all_12_categories_and_separate_scores(self):
        self.assertEqual(set(CATEGORY_SPEC_SCHEMAS.keys()), set(CATEGORIES.keys()))
        self.assertEqual(len(CATEGORY_SPEC_SCHEMAS), 12)

        laptops = get_category_schema("laptops")
        self.assertTrue(laptops.detailed_normalization)
        self.assertIn("gpu", laptops.required_keys())
        self.assertTrue(laptops.is_not_applicable("battery_mah"))
        self.assertFalse(laptops.is_not_applicable("battery_wh"))
        for score_key in EDITORIAL_SCORE_FIELDS["laptops"]:
            self.assertNotIn(score_key, laptops.field_map())

        smartphones = get_category_schema("smartphones")
        self.assertTrue(smartphones.detailed_normalization)
        # Smartphones DO have integrated GPU (optional/unreported); only discrete GPU is N/A
        self.assertIn("gpu", smartphones.field_map())
        self.assertFalse(smartphones.is_not_applicable("gpu"))
        self.assertTrue(smartphones.is_not_applicable("discrete_gpu"))
        self.assertTrue(smartphones.is_not_applicable("battery_wh"))
        self.assertTrue(smartphones.is_not_applicable("webcam_label"))
        self.assertFalse(smartphones.is_not_applicable("battery_mah"))

    def test_schema_distinguishes_missing_not_applicable_invalid_and_genuine_zero(self):
        monitors = get_category_schema("monitors")
        self.assertEqual(monitors.classify_value("usbc_pd_watts", 0), "present")
        self.assertEqual(monitors.classify_value("usbc_pd_watts", None), "missing")
        self.assertEqual(monitors.classify_value("size_in", 0), "invalid")

        smartphones = get_category_schema("smartphones")
        self.assertEqual(smartphones.classify_value("gpu", None), "missing")
        self.assertEqual(smartphones.classify_value("discrete_gpu", None), "not_applicable")
        self.assertEqual(smartphones.classify_value("battery_wh", None), "not_applicable")
        self.assertEqual(smartphones.classify_value("ram_gb", None, parse_failed=True), "invalid")
        self.assertEqual(smartphones.classify_value("ram_gb", 0), "invalid")

    def test_smartphone_gpu_distinguishes_unreported_vs_present_vs_not_applicable(self):
        base_phone = {
            "Brand": "Samsung",
            "Product Name": "S26",
            "Category": "Phone",
            "Processor ": "Exynos 2600",
            "GPU": None,
            "Ram": "12GB",
            "Storage": "512GB",
            "Dispaly Size(In)": "15.93cm",
            "Resolution/Display type": "2340 x 1080 FHD+",
            "Refresh Rate": "120Hz",
            "Battery": "4300mAh",
            "Camera": "50.0 MP",
            "Price": "\u20b997,999",
            "Retailer listing URL": "https://www.amazon.in/dp/B0S26TEST",
            "Data checked": "2026-11-30",
        }
        rec_unreported, _ = normalize_row(base_phone, 2, "t.xlsx", "Sheet1")
        assert rec_unreported is not None
        self.assertIsNone(rec_unreported["specs"]["gpu"])
        self.assertEqual(rec_unreported["spec_field_states"]["gpu"], "missing")
        self.assertEqual(rec_unreported["spec_field_states"]["discrete_gpu"], "not_applicable")
        self.assertEqual(rec_unreported["spec_field_states"]["battery_wh"], "not_applicable")
        self.assertEqual(rec_unreported["validation"]["error_count"], 0)
        codes = [f["code"] for f in rec_unreported["validation"]["findings"]]
        self.assertIn("unreported_integrated_gpu", codes)
        self.assertNotIn("not_applicable_field", codes)

        phone_with_unknown = dict(base_phone, GPU="Unknown")
        rec_unknown, _ = normalize_row(phone_with_unknown, 3, "t.xlsx", "Sheet1")
        assert rec_unknown is not None
        self.assertIsNone(rec_unknown["specs"]["gpu"])
        self.assertEqual(rec_unknown["spec_field_states"]["gpu"], "missing")
        self.assertEqual(rec_unknown["spec_field_states"]["discrete_gpu"], "not_applicable")

        phone_with_igpu = dict(base_phone, GPU="Xclipse 950")
        rec_present, _ = normalize_row(phone_with_igpu, 4, "t.xlsx", "Sheet1")
        assert rec_present is not None
        self.assertEqual(rec_present["specs"]["gpu"], "Xclipse 950")
        self.assertEqual(rec_present["spec_field_states"]["gpu"], "present")
        self.assertEqual(rec_present["spec_field_states"]["discrete_gpu"], "not_applicable")

    def test_brand_and_category_normalization(self):
        self.assertEqual(normalize_brand("Asus")["value"], "ASUS")
        self.assertTrue(normalize_brand("Asus")["normalized"])
        self.assertEqual(normalize_brand("hp")["value"], "HP")
        self.assertEqual(normalize_brand("one plus")["value"], "OnePlus")
        self.assertEqual(normalize_brand("Lenovo")["value"], "Lenovo")

        self.assertEqual(normalize_category("Laptop")["value"], "laptops")
        self.assertEqual(normalize_category("Phone")["value"], "smartphones")
        self.assertEqual(normalize_category("unknown gadget")["status"], "invalid")

    def test_processor_and_gpu_cleanup_without_guessing(self):
        proc = clean_processor_text("AMD Ryzen\u2122 7 - 7445HS  ")
        self.assertEqual(proc["value"], "AMD Ryzen 7 - 7445HS")
        gpu = clean_gpu_text("  NVIDIA GeForce RTX 5050 - 8 GB GDDR7 ")
        self.assertEqual(gpu["value"], "NVIDIA GeForce RTX 5050 - 8 GB GDDR7")
        self.assertEqual(clean_gpu_text(None)["status"], "missing")
        self.assertEqual(clean_gpu_text("N/A")["status"], "missing")
        self.assertEqual(clean_gpu_text("#REF!")["status"], "invalid")

    def test_ram_parsing_and_expandable_note(self):
        r1 = parse_ram("8 GB DDR5")
        self.assertEqual(r1["capacity_gb"], 8)
        self.assertEqual(r1["memory_type"], "DDR5")
        self.assertIsNone(r1["expandable_max_gb"])

        r2 = parse_ram("16GB DDR5 RAM, Expandable upto 32 GB")
        self.assertEqual(r2["capacity_gb"], 16)
        self.assertEqual(r2["memory_type"], "DDR5")
        self.assertEqual(r2["expandable_max_gb"], 32)
        self.assertEqual(r2["status"], "present")

    def test_storage_parsing_uses_decimal_1000_gb_per_tb(self):
        s1 = parse_storage("1TB")
        self.assertEqual(s1["capacity_gb"], 1000)
        self.assertNotEqual(s1["capacity_gb"], 1024)
        self.assertEqual(s1["advertised_tb"], 1.0)
        self.assertIsNone(s1["storage_type"])

        s2 = parse_storage("1 TB PCIe SSD, upgradable up to 2TB")
        self.assertEqual(s2["capacity_gb"], 1000)
        self.assertEqual(s2["advertised_tb"], 1.0)
        self.assertEqual(s2["storage_type"], "PCIe SSD")
        self.assertEqual(s2["expandable_max_gb"], 2000)

        s3 = parse_storage("512 GB SSD")
        self.assertEqual(s3["capacity_gb"], 512)
        self.assertIsNone(s3["advertised_tb"])
        self.assertEqual(s3["storage_type"], "SSD")

    def test_display_size_cm_conversion_and_malformed_rejection(self):
        cm_case = parse_display_size("15.93cm", header_hint_unit="in")
        self.assertEqual(cm_case["status"], "present")
        self.assertEqual(cm_case["display_size_cm"], 15.93)
        self.assertEqual(cm_case["display_size_in"], 6.27)
        self.assertTrue(cm_case["conversion_applied"])

        in_case = parse_display_size('15.6"', header_hint_unit="in")
        self.assertEqual(in_case["display_size_in"], 15.6)
        self.assertIsNone(in_case["display_size_cm"])

        bad_case = parse_display_size("16''1", header_hint_unit="in")
        self.assertEqual(bad_case["status"], "invalid")
        self.assertIsNone(bad_case["display_size_in"])
        self.assertEqual(bad_case["raw"], "16''1")

    def test_display_resolution_and_refresh_rate_parsing(self):
        res1 = parse_display_resolution("1920 x 1200/Anti-Glare")
        self.assertEqual(res1["width_px"], 1920)
        self.assertEqual(res1["height_px"], 1200)
        self.assertEqual(res1["resolution_label"], "1920x1200")
        self.assertEqual(res1["display_panel_or_finish"], "Anti-Glare")

        res2 = parse_display_resolution(" 2640*1216 (FHD+)")
        self.assertEqual(res2["width_px"], 2640)
        self.assertEqual(res2["height_px"], 1216)
        self.assertEqual(res2["resolution_label"], "2640x1216")
        self.assertEqual(res2["display_panel_or_finish"], "FHD+")
        self.assertEqual(res2["marketing_tier"], "FHD")

        res3 = parse_display_resolution(" 3024 \u00d7 1964/ Liquid Retina XDR display")
        self.assertEqual(res3["width_px"], 3024)
        self.assertEqual(res3["height_px"], 1964)
        self.assertEqual(res3["display_panel_or_finish"], "Liquid Retina XDR display")

        self.assertEqual(parse_refresh_rate("165Hz")["refresh_hz"], 165)
        self.assertEqual(parse_refresh_rate("120 Hz")["refresh_hz"], 120)
        self.assertEqual(parse_refresh_rate("144hz")["refresh_hz"], 144)
        self.assertEqual(parse_refresh_rate("120HZ")["refresh_hz"], 120)
        self.assertEqual(parse_refresh_rate("bad hz")["status"], "invalid")

    def test_battery_strictly_separates_wh_and_mah_without_conversion(self):
        wh = parse_battery("72.4Whr")
        self.assertEqual(wh["battery_wh"], 72.4)
        self.assertIsNone(wh["battery_mah"])

        mah = parse_battery("4,850 mAh")
        self.assertEqual(mah["battery_mah"], 4850)
        self.assertIsNone(mah["battery_wh"])

        unitless = parse_battery("5000")
        self.assertEqual(unitless["status"], "invalid")
        self.assertIsNone(unitless["battery_wh"])
        self.assertIsNone(unitless["battery_mah"])

    def test_inr_currency_parsing(self):
        self.assertEqual(parse_inr_price("\u20b91,16,537")["amount_inr"], 116537)
        self.assertEqual(parse_inr_price("\n\u20b959,999")["amount_inr"], 59999)
        self.assertEqual(parse_inr_price("\u20b9 97999")["amount_inr"], 97999)
        self.assertEqual(parse_inr_price("$999")["status"], "invalid")
        self.assertEqual(parse_inr_price("0")["status"], "invalid")

    def test_url_classification_role_mismatch_and_dates(self):
        oem_family = classify_and_validate_url(
            "https://www.asus.com/in/laptops/for-gaming/tuf-gaming/2021-asus-tuf-gaming-a15/where-to-buy/",
            declared_column_role="retailer_listing_url",
        )
        self.assertEqual(oem_family["source_classification"], "manufacturer_product_family")
        self.assertTrue(oem_family["role_mismatch"])
        self.assertTrue(oem_family["is_product_family_url"])
        self.assertEqual(oem_family["url_slug_hints"]["year_slug"], 2021)

        oem_store = classify_and_validate_url(
            "https://in.nothing.tech/products/phone-4a-pro?Colour=Pink&Capacity=12%2B256GB",
            declared_column_role="retailer_listing_url",
        )
        self.assertEqual(oem_store["source_classification"], "manufacturer_direct_store")
        self.assertTrue(oem_store["role_mismatch"])
        self.assertTrue(oem_store["is_exact_variant_url"])

        retailer = classify_and_validate_url(
            "https://www.amazon.in/dp/B0EXAMPLE123",
            declared_column_role="retailer_listing_url",
        )
        self.assertEqual(retailer["source_classification"], "retailer_offer")
        self.assertFalse(retailer["role_mismatch"])

        self.assertEqual(parse_verification_date("2026-11-30")["iso_date"], "2026-11-30")
        self.assertEqual(parse_verification_date("30/11/2026")["iso_date"], "2026-11-30")
        self.assertEqual(parse_verification_date(46000)["status"], "present")
        self.assertEqual(parse_verification_date(None)["status"], "missing")

    def test_error_records_are_never_production_ready_and_conflicts_stay_suspected(self):
        raw_row = {
            "Brand": "Apple",
            "Product Name": "Macbook Pro",
            "Category": "Laptop",
            "Processor ": "M5 Pro Chip",
            "GPU": None,
            "Ram": "24GB",
            "Storage": "1TB",
            "Dispaly Size(In)": "16''1",
            "Resolution/Display type": "3024 x 1964/ Liquid Retina XDR display",
            "Refresh Rate": "120Hz",
            "Battery": "72.4Whr",
            "Camera": "12MP Webcam",
            "Price": "\u20b9359900",
            "Retailer listing URL": "https://www.apple.com/in/shop/buy-mac/macbook-pro/16-inch-space-black-standard-display-apple-m5-pro-chip-18-core-cpu-20-core-gpu-24gb-memory-1tb-storage",
            "Data checked": None,
            "Collector Notes": "Need to verify exact SKU",
        }
        rec, rej = normalize_row(raw_row, row_number=4, file_name="pilot.xlsx", sheet_name="Sheet1")
        self.assertIsNone(rej)
        assert rec is not None
        self.assertIsNone(rec["specs"]["display_size_in"])
        self.assertEqual(rec["spec_field_states"]["display_size_in"], "invalid")
        self.assertEqual(rec["specs"]["storage_gb"], 1000)
        self.assertEqual(rec["unrecognized_fields"], {"Collector Notes": "Need to verify exact SKU"})
        self.assertEqual(rec["source_meta"]["raw_row"]["Dispaly Size(In)"], "16''1")

        # Strict production-readiness gating on records containing validation errors
        self.assertFalse(rec["trust"]["is_verified"])
        self.assertFalse(rec["trust"]["is_production_ready"])
        self.assertIn("validation_errors_present", rec["trust"]["production_blockers"])
        self.assertTrue(rec["validation"]["has_blocking_errors"])
        self.assertFalse(rec["validation"]["passes_schema_validation"])
        self.assertFalse(rec["validation"]["is_production_ready"])
        self.assertEqual(rec["validation"]["ingestion_disposition"], "blocked_errors")

        # Suspected conflicts remain warnings phrased as unverified/suspected, never factual errors
        conflicts = [f for f in rec["validation"]["findings"] if f["code"] == "potential_spec_conflict"]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["severity"], "warning")
        self.assertIn("Suspected", conflicts[0]["message"])
        self.assertIn("unverified", conflicts[0]["message"].lower())

    def test_url_capacity_parameter_and_asus_conflict_remain_non_factual_warnings(self):
        base = {
            "Brand": "Nothing",
            "Product Name": "4A Pro",
            "Category": "Phone",
            "Processor ": "Snapdragon 7 Gen 4",
            "GPU": None,
            "Ram": "8GB",
            "Storage": "256GB",
            "Dispaly Size(In)": "6.83",
            "Resolution/Display type": "2800 x 1260",
            "Refresh Rate": "144hz",
            "Battery": "5400 mAh",
            "Camera": "50MP",
            "Price": "\u20b959,999",
            "Retailer listing URL": "https://in.nothing.tech/products/phone-4a-pro?Colour=Pink&Capacity=12%2B256GB",
            "Data checked": None,
        }
        rec, _ = normalize_row(base, row_number=10, file_name="pilot.xlsx", sheet_name="Sheet1")
        assert rec is not None
        codes = {f["code"]: f for f in rec["validation"]["findings"]}
        self.assertIn("potential_spec_conflict", codes)
        self.assertEqual(codes["potential_spec_conflict"]["severity"], "warning")
        self.assertIn("12 GB", codes["potential_spec_conflict"]["message"])
        self.assertIn("Suspected", codes["potential_spec_conflict"]["message"])

        asus_row = {
            "Brand": "Asus",
            "Product Name": "Tuf Gaming A15",
            "Category": "Laptop",
            "Processor ": "AMD Ryzen 7 7435HS",
            "GPU": "NVIDIA GeForce RTX 3050",
            "Ram": "16GB DDR5",
            "Storage": "512GB",
            "Dispaly Size(In)": "15.6",
            "Resolution/Display type": "1920 x 1080/ anti-glare",
            "Refresh Rate": "144Hz",
            "Battery": "73Whr",
            "Camera": "720 HD Webcam",
            "Price": "\u20b9 97,990",
            "Retailer listing URL": "https://www.asus.com/in/laptops/for-gaming/tuf-gaming/2021-asus-tuf-gaming-a15/where-to-buy/",
            "Data checked": None,
        }
        asus_rec, _ = normalize_row(asus_row, row_number=6, file_name="pilot.xlsx", sheet_name="Sheet1")
        assert asus_rec is not None
        asus_conflicts = [f for f in asus_rec["validation"]["findings"] if f["code"] == "potential_spec_conflict"]
        self.assertEqual(len(asus_conflicts), 1)
        self.assertEqual(asus_conflicts[0]["severity"], "warning")
        self.assertIn("Suspected", asus_conflicts[0]["message"])

    def test_cross_row_duplicates_block_production_readiness(self):
        row_a = {
            "Brand": "Lenovo",
            "Product Name": "LOQ Essential 15IRH11",
            "Category": "Laptop",
            "Processor ": "Intel i5 205H",
            "GPU": "RTX 3050",
            "Ram": "8 GB DDR5",
            "Storage": "512 GB SSD",
            "Dispaly Size(In)": "15.3",
            "Resolution/Display type": "1920 x 1200",
            "Refresh Rate": "165Hz",
            "Battery": "60Whr",
            "Camera": "720p",
            "Price": "\u20b91,16,537",
            "Retailer listing URL": "https://www.amazon.in/dp/B0TEST1",
            "Data checked": "2026-11-30",
        }
        row_b = dict(row_a)
        row_c = dict(row_a, Ram="16 GB DDR5")

        r1, _ = normalize_row(row_a, 2, "t.xlsx", "Sheet1")
        r2, _ = normalize_row(row_b, 3, "t.xlsx", "Sheet1")
        r3, _ = normalize_row(row_c, 4, "t.xlsx", "Sheet1")
        assert r1 and r2 and r3

        # Clean before duplicate check
        self.assertTrue(r1["validation"]["passes_schema_validation"])
        self.assertFalse(r1["trust"]["is_production_ready"])

        cross = _run_cross_row_checks([r1, r2, r3])
        cross_codes = [c["code"] for c in cross]
        self.assertIn("duplicate_record", cross_codes)
        self.assertIn("near_duplicate_variant", cross_codes)

        # Cross-row duplicate error flips readiness blockers cleanly
        self.assertTrue(r1["validation"]["has_blocking_errors"])
        self.assertFalse(r1["validation"]["passes_schema_validation"])
        self.assertEqual(r1["validation"]["ingestion_disposition"], "blocked_errors")
        self.assertFalse(r1["trust"]["is_production_ready"])
        self.assertIn("validation_errors_present", r1["trust"]["production_blockers"])

    def test_xlsx_reader_formulas_missing_cache_formula_errors_and_multiple_sheets(self):
        headers = [
            "Brand", "Product Name", "Category", "Processor ", "GPU", "Ram", "Storage",
            "Dispaly Size(In)", "Resolution/Display type", "Refresh Rate", "Battery",
            "Camera", "Price", "Retailer listing URL", "Data checked",
        ]
        laptop_row = [
            "HP", "Victus 15-fb3385AX", "Laptop", "AMD Ryzen 7 7445HS", "RTX 4050",
            "16 GB RAM", "512 GB SSD", 15.6, "1920 x 1080/ anti-glare", "144Hz", "70 Whr",
            "720p HD", {"formula": "140000+2990", "cached": 142990, "type": "n"},
            "https://www.amazon.in/dp/B0HPTEST", "2026-11-30",
        ]
        formula_missing_cache_row = [
            "Nothing", "4A Pro", "Phone",
            {"formula": "UPPER(\"Snapdragon 7 Gen 4\")", "cached": "Snapdragon 7 Gen 4", "type": "str"},
            None, "12GB", "256GB", 6.83, "2800 x 1260", "144hz", "5400 mAh", "50MP",
            {"formula": "50000+9999", "cached": None, "type": "n"},
            "https://www.amazon.in/dp/B0NOTHING", "2026-11-30",
        ]
        formula_error_row = [
            "Apple", "18 Pro Max", "Phone",
            {"formula": "1/0", "cached": "#DIV/0!", "type": "e"},
            None, "12GB", "256GB", 6.9, "2868x1320", "120Hz", "5000 mAh", "48MP",
            179900, "https://www.amazon.in/dp/B0IPHONE18", "2026-11-30",
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            wb_path = os.path.join(tmpdir, "multi.xlsx")
            _build_synthetic_xlsx(
                wb_path,
                sheets={
                    "LaptopsSheet": [headers, laptop_row],
                    "PhonesSheet": [headers, formula_missing_cache_row, formula_error_row],
                },
                use_leading_slash_targets=True,
            )

            self.assertEqual(list_xlsx_sheets(wb_path), ["LaptopsSheet", "PhonesSheet"])

            res_sheet1 = normalize_workbook(wb_path)
            self.assertEqual(res_sheet1["validation_report"]["summary"]["sheet_name"], "LaptopsSheet")
            p1 = res_sheet1["normalized_products"]["products"][0]
            self.assertEqual(p1["pricing_and_source"]["reference_price_inr"], 142990)
            self.assertEqual(p1["validation"]["error_count"], 0)
            self.assertFalse(p1["trust"]["is_production_ready"])

            res_sheet2 = normalize_workbook(wb_path, sheet_name="PhonesSheet")
            self.assertEqual(res_sheet2["validation_report"]["summary"]["sheet_name"], "PhonesSheet")
            p_uncached, p_err = res_sheet2["normalized_products"]["products"]

            # Row 2 in PhonesSheet: cached string formula read cleanly; uncached Price formula NOT guessed & flagged
            self.assertEqual(p_uncached["specs"]["processor"], "Snapdragon 7 Gen 4")
            self.assertIsNone(p_uncached["pricing_and_source"]["reference_price_inr"])
            uncached_codes = [f["code"] for f in p_uncached["validation"]["findings"]]
            self.assertIn("missing_cached_formula_value", uncached_codes)
            self.assertIn("missing_price", uncached_codes)
            self.assertEqual(p_uncached["validation"]["ingestion_disposition"], "blocked_errors")

            # Row 3 in PhonesSheet: t="e" formula error (#DIV/0!) rejected cleanly as invalid processor
            self.assertIsNone(p_err["specs"]["processor"])
            self.assertEqual(p_err["spec_field_states"]["processor"], "invalid")
            err_codes = [f["code"] for f in p_err["validation"]["findings"]]
            self.assertIn("excel_formula_error", err_codes)

            with self.assertRaises(WorkbookReadError):
                read_xlsx_sheet(wb_path, sheet_name="MissingSheet")

    def test_xlsx_reader_rejects_malformed_workbooks_cleanly(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_zip = os.path.join(tmpdir, "not_a_zip.xlsx")
            with open(bad_zip, "w", encoding="utf-8") as fh:
                fh.write("definitely not an xlsx zip archive")
            with self.assertRaises(WorkbookReadError):
                read_xlsx_sheet(bad_zip)

            missing_parts = os.path.join(tmpdir, "missing_workbook_xml.xlsx")
            with zipfile.ZipFile(missing_parts, "w") as zf:
                zf.writestr("[Content_Types].xml", "<Types/>")
            with self.assertRaises(WorkbookReadError):
                read_xlsx_sheet(missing_parts)

            corrupt_xml = os.path.join(tmpdir, "corrupt_xml.xlsx")
            with zipfile.ZipFile(corrupt_xml, "w") as zf:
                zf.writestr(
                    "xl/workbook.xml",
                    '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                    '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>',
                )
                zf.writestr(
                    "xl/_rels/workbook.xml.rels",
                    '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
                    '</Relationships>',
                )
                zf.writestr("xl/worksheets/sheet1.xml", "<worksheet><broken>")
            with self.assertRaises(WorkbookReadError):
                read_xlsx_sheet(corrupt_xml)

            bad_ss_ref = os.path.join(tmpdir, "bad_shared_string.xlsx")
            _build_synthetic_xlsx(bad_ss_ref, {"Sheet1": [["Brand"]]})
            with zipfile.ZipFile(bad_ss_ref, "w") as zf:
                zf.writestr(
                    "xl/sharedStrings.xml",
                    '<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>OnlyOne</t></si></sst>',
                )
                zf.writestr(
                    "xl/workbook.xml",
                    '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                    '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>',
                )
                zf.writestr(
                    "xl/_rels/workbook.xml.rels",
                    '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
                    '</Relationships>',
                )
                zf.writestr(
                    "xl/worksheets/sheet1.xml",
                    '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<sheetData><row r="1"><c r="A1" t="s"><v>99</v></c></row></sheetData></worksheet>',
                )
            with self.assertRaises(WorkbookReadError):
                read_xlsx_sheet(bad_ss_ref)

    def test_cli_exploratory_default_vs_strict_mode_exit_codes_and_determinism(self):
        headers = [
            "Brand", "Product Name", "Category", "Processor ", "GPU", "Ram", "Storage",
            "Dispaly Size(In)", "Resolution/Display type", "Refresh Rate", "Battery",
            "Camera", "Price", "Retailer listing URL", "Data checked",
        ]
        clean_row = [
            "Lenovo", "LOQ 15IRH11", "Laptop", "Intel i5 205H", "RTX 3050",
            "8 GB DDR5", "512 GB SSD", 15.3, "1920 x 1200/Anti-Glare", "165Hz",
            "60Whr", "720p HD Webcam", "\u20b91,16,537",
            "https://www.amazon.in/dp/B0LOQTEST", "2026-11-30",
        ]
        error_row = [
            "Apple", "Macbook Pro", "Laptop", "M5 Pro Chip", None,
            "24GB", "1TB", "16''1", "3024 x 1964/ Liquid Retina XDR display", "120Hz",
            "72.4Whr", "12MP Webcam", "\u20b9359900",
            "https://www.apple.com/in/shop/buy-mac/macbook-pro/16-inch-space-black-standard-display-apple-m5-pro-chip-18-core-cpu-20-core-gpu-24gb-memory-1tb-storage",
            None,
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            clean_xlsx = os.path.join(tmpdir, "clean.xlsx")
            err_xlsx = os.path.join(tmpdir, "with_errors.xlsx")
            out_dir = os.path.join(tmpdir, "out")
            _build_synthetic_xlsx(clean_xlsx, {"Sheet1": [headers, clean_row]})
            _build_synthetic_xlsx(err_xlsx, {"Sheet1": [headers, error_row]})

            # Deterministic repeat runs
            self.assertEqual(normalize_workbook(err_xlsx), normalize_workbook(err_xlsx))

            # Exploratory default returns 0 even when validation errors exist
            buf_out, buf_err = io.StringIO(), io.StringIO()
            with redirect_stdout(buf_out), redirect_stderr(buf_err):
                code_default = cli_main([err_xlsx, "--output-dir", out_dir])
            self.assertEqual(code_default, 0)
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "normalized_products.json")))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "validation_report.md")))

            # --strict returns non-zero when validation errors exist
            buf_out, buf_err = io.StringIO(), io.StringIO()
            with redirect_stdout(buf_out), redirect_stderr(buf_err):
                code_strict_err = cli_main([err_xlsx, "--output-dir", out_dir, "--strict"])
            self.assertNotEqual(code_strict_err, 0)
            self.assertIn("Strict validation failed", buf_err.getvalue())

            # --strict returns 0 when 0 errors and 0 rejected rows exist
            buf_out, buf_err = io.StringIO(), io.StringIO()
            with redirect_stdout(buf_out), redirect_stderr(buf_err):
                code_strict_ok = cli_main([clean_xlsx, "--output-dir", out_dir, "--strict"])
            self.assertEqual(code_strict_ok, 0)


if __name__ == "__main__":
    unittest.main()
