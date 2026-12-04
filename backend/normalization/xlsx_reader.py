"""
Read-only pure-Python XLSX reader using standard library `zipfile` and `xml.etree.ElementTree`.

Reads sheets, sparse cell column indices, shared strings, inline strings, numeric
dates, and worksheet hyperlink targets while never opening the source workbook in write mode.
"""

from dataclasses import dataclass, field
import posixpath
import re
from typing import Any, Dict, List, Optional, Tuple
import xml.etree.ElementTree as ET
import zipfile


class WorkbookReadError(ValueError):
    """Raised when an Excel workbook is malformed, unreadable, or lacks expected structure."""


_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS = {"main": _NS_MAIN, "r": _NS_REL}

# Built-in Excel date numFmtIds (14-22, 45-47)
_BUILTIN_DATE_FMT_IDS = {14, 15, 16, 17, 18, 19, 20, 21, 22, 45, 46, 47}


def _col_ref_to_index(cell_ref: str) -> int:
    m = re.match(r"^([A-Za-z]+)", cell_ref or "")
    if not m:
        return 0
    idx = 0
    for ch in m.group(1).upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _is_date_format(fmt_id: int, fmt_code: str) -> bool:
    if fmt_id in _BUILTIN_DATE_FMT_IDS:
        return True
    if not fmt_code:
        return False
    low = re.sub(r'"[^"]*"|\[[^\]]*\]', "", fmt_code.lower())
    return any(tok in low for tok in ("yy", "dd", "mm"))


@dataclass(frozen=True)
class WorkbookSheetData:
    sheet_name: str
    headers: List[str]
    rows: List[Dict[str, Any]]  # Each item: {"row_number", "cells", "hyperlinks", "missing_formula_cache", "formula_errors"}
    available_sheets: Tuple[str, ...] = field(default_factory=tuple)


def _resolve_zip_member(target: str, base_dir: str = "xl") -> str:
    clean = (target or "").replace("\\", "/")
    if clean.startswith("/"):
        norm = clean.lstrip("/")
    elif clean.startswith(f"{base_dir}/"):
        norm = clean
    else:
        norm = f"{base_dir}/{clean}"
    return posixpath.normpath(norm)


def _open_workbook_zip(xlsx_path: str) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(xlsx_path, "r")
    except zipfile.BadZipFile as exc:
        raise WorkbookReadError(f"Malformed workbook (invalid ZIP container): {xlsx_path}") from exc
    except OSError as exc:
        raise WorkbookReadError(f"Unable to open workbook {xlsx_path!r}: {exc}") from exc


def _parse_xml_member(zf: zipfile.ZipFile, names: set, member_path: str) -> ET.Element:
    if member_path not in names:
        raise WorkbookReadError(f"Malformed workbook: missing required part {member_path!r}.")
    try:
        return ET.fromstring(zf.read(member_path))
    except ET.ParseError as exc:
        raise WorkbookReadError(f"Malformed workbook XML in {member_path!r}: {exc}") from exc


def list_xlsx_sheets(xlsx_path: str) -> List[str]:
    """Return worksheet names defined in an .xlsx workbook without modifying it."""
    with _open_workbook_zip(xlsx_path) as zf:
        names = set(zf.namelist())
        wb_root = _parse_xml_member(zf, names, "xl/workbook.xml")
        return [
            s.attrib.get("name", "")
            for s in wb_root.findall("main:sheets/main:sheet", _NS)
            if s.attrib.get("name")
        ]


def read_xlsx_sheet(xlsx_path: str, sheet_name: Optional[str] = None) -> WorkbookSheetData:
    """Read an .xlsx worksheet deterministically without modifying the source file."""
    with _open_workbook_zip(xlsx_path) as zf:
        names = set(zf.namelist())

        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = _parse_xml_member(zf, names, "xl/sharedStrings.xml")
            for si in ss_root.findall("main:si", _NS):
                parts = [t.text or "" for t in si.iter(f"{{{_NS_MAIN}}}t")]
                shared_strings.append("".join(parts))

        num_fmts: Dict[int, str] = {}
        cell_xfs: List[int] = []
        if "xl/styles.xml" in names:
            st_root = _parse_xml_member(zf, names, "xl/styles.xml")
            nf_el = st_root.find("main:numFmts", _NS)
            if nf_el is not None:
                for nf in nf_el.findall("main:numFmt", _NS):
                    try:
                        num_fmts[int(nf.attrib["numFmtId"])] = nf.attrib.get("formatCode", "")
                    except (KeyError, ValueError) as exc:
                        raise WorkbookReadError(f"Malformed numFmt entry in xl/styles.xml: {exc}") from exc
            cx_el = st_root.find("main:cellXfs", _NS)
            if cx_el is not None:
                for xf in cx_el.findall("main:xf", _NS):
                    try:
                        cell_xfs.append(int(xf.attrib.get("numFmtId", 0)))
                    except ValueError as exc:
                        raise WorkbookReadError(f"Malformed xf entry in xl/styles.xml: {exc}") from exc

        wb_root = _parse_xml_member(zf, names, "xl/workbook.xml")
        rels_root = _parse_xml_member(zf, names, "xl/_rels/workbook.xml.rels")
        rel_map: Dict[str, str] = {}
        for rel in rels_root:
            r_id = rel.attrib.get("Id")
            r_target = rel.attrib.get("Target")
            if r_id and r_target is not None:
                rel_map[r_id] = r_target

        sheets = wb_root.findall("main:sheets/main:sheet", _NS)
        if not sheets:
            raise WorkbookReadError("Workbook contains no sheets.")

        available_sheets = tuple(s.attrib.get("name", "") for s in sheets if s.attrib.get("name"))

        selected = None
        if sheet_name is not None:
            for s in sheets:
                if s.attrib.get("name") == sheet_name:
                    selected = s
                    break
            if selected is None:
                raise WorkbookReadError(
                    f"Sheet {sheet_name!r} not found in workbook (available: {list(available_sheets)})."
                )
        else:
            selected = sheets[0]

        chosen_name = selected.attrib.get("name")
        rid = selected.attrib.get(f"{{{_NS_REL}}}id")
        if not chosen_name or not rid or rid not in rel_map:
            raise WorkbookReadError(f"Malformed sheet relationship metadata for sheet {chosen_name!r}.")

        sheet_path = _resolve_zip_member(rel_map[rid], base_dir="xl")
        sheet_dir = posixpath.dirname(sheet_path)
        sheet_file = posixpath.basename(sheet_path)
        sheet_rels_path = posixpath.join(sheet_dir, "_rels", f"{sheet_file}.rels")

        # Load cell hyperlinks if present
        hlink_targets: Dict[str, str] = {}
        if sheet_rels_path in names:
            sr_root = _parse_xml_member(zf, names, sheet_rels_path)
            for rel in sr_root:
                r_id = rel.attrib.get("Id")
                r_target = rel.attrib.get("Target")
                if r_id and r_target is not None:
                    hlink_targets[r_id] = r_target

        sh_root = _parse_xml_member(zf, names, sheet_path)
        hyperlinks_by_ref: Dict[str, str] = {}
        for hl in sh_root.findall("main:hyperlinks/main:hyperlink", _NS):
            h_rid = hl.attrib.get(f"{{{_NS_REL}}}id")
            ref = hl.attrib.get("ref")
            if ref and h_rid and h_rid in hlink_targets:
                url = hlink_targets[h_rid]
                loc = hl.attrib.get("location")
                hyperlinks_by_ref[ref] = f"{url}#{loc}" if loc and "#" not in url else url

        raw_rows: List[Tuple[int, Dict[int, Any], Dict[int, str], Dict[int, str], Dict[int, str]]] = []
        max_col = -1

        for row_el in sh_root.findall("main:sheetData/main:row", _NS):
            try:
                row_num = int(row_el.attrib.get("r", len(raw_rows) + 1))
            except ValueError as exc:
                raise WorkbookReadError(f"Invalid row number attribute in {sheet_path!r}: {exc}") from exc

            row_vals: Dict[int, Any] = {}
            row_links: Dict[int, str] = {}
            row_missing_cache: Dict[int, str] = {}
            row_formula_errors: Dict[int, str] = {}

            for cell in row_el.findall("main:c", _NS):
                ref = cell.attrib.get("r", "")
                col_idx = _col_ref_to_index(ref)
                max_col = max(max_col, col_idx)
                ctype = cell.attrib.get("t", "n")
                s_idx = None
                if "s" in cell.attrib:
                    try:
                        s_idx = int(cell.attrib["s"])
                    except ValueError as exc:
                        raise WorkbookReadError(f"Invalid style index at cell {ref or '?'} in {sheet_path!r}.") from exc

                fmt_id = cell_xfs[s_idx] if (s_idx is not None and s_idx < len(cell_xfs)) else 0
                fmt_code = num_fmts.get(fmt_id, "")

                f_el = cell.find("main:f", _NS)
                v_el = cell.find("main:v", _NS)
                is_el = cell.find("main:is", _NS)
                val: Any = None

                has_formula = f_el is not None
                has_cached_v = v_el is not None and v_el.text not in (None, "")

                if ctype == "s" and has_cached_v:
                    try:
                        ss_idx = int(v_el.text)  # type: ignore[arg-type]
                        val = shared_strings[ss_idx]
                    except (ValueError, IndexError) as exc:
                        raise WorkbookReadError(
                            f"Invalid shared string reference at cell {ref or '?'} in {sheet_path!r}."
                        ) from exc
                elif ctype == "inlineStr" and is_el is not None:
                    val = "".join(t.text or "" for t in is_el.iter(f"{{{_NS_MAIN}}}t"))
                elif ctype == "b" and has_cached_v:
                    val = v_el.text == "1"  # type: ignore[union-attr]
                elif ctype == "e" and has_cached_v:
                    err_txt = str(v_el.text)  # type: ignore[union-attr]
                    val = err_txt
                    row_formula_errors[col_idx] = err_txt
                elif ctype == "str" and v_el is not None:
                    val = v_el.text or ""
                elif has_cached_v:
                    txt = str(v_el.text)  # type: ignore[union-attr]
                    try:
                        num = float(txt)
                        if _is_date_format(fmt_id, fmt_code):
                            val = num
                        elif num.is_integer():
                            val = int(num)
                        else:
                            val = num
                    except ValueError:
                        val = txt
                elif has_formula:
                    # Formula present in <f> without a cached <v> value: do not evaluate or guess
                    formula_expr = (f_el.text or "").strip() if f_el is not None else ""
                    row_missing_cache[col_idx] = formula_expr or "<formula>"
                    val = None

                row_vals[col_idx] = val
                if ref in hyperlinks_by_ref:
                    row_links[col_idx] = hyperlinks_by_ref[ref]

            raw_rows.append((row_num, row_vals, row_links, row_missing_cache, row_formula_errors))

    if not raw_rows:
        return WorkbookSheetData(sheet_name=chosen_name, headers=[], rows=[], available_sheets=available_sheets)

    header_row_num, header_vals, _, _, _ = raw_rows[0]
    if not header_vals:
        raise WorkbookReadError(f"Missing header row at row {header_row_num} in sheet {chosen_name!r}.")

    headers: List[str] = []
    seen_headers: Dict[str, int] = {}
    for c_idx in range(max_col + 1):
        raw_h = header_vals.get(c_idx)
        h_text = str(raw_h) if raw_h is not None else f"__col_{c_idx + 1}"
        if h_text in seen_headers:
            seen_headers[h_text] += 1
            h_text = f"{h_text}__{seen_headers[h_text]}"
        else:
            seen_headers[h_text] = 1
        headers.append(h_text)

    data_rows: List[Dict[str, Any]] = []
    for row_num, vals, links, missing_cache, f_errors in raw_rows[1:]:
        # Skip completely empty trailing rows unless they contain links or formula metadata
        has_values = any(v is not None and str(v).strip() != "" for v in vals.values())
        if not has_values and not links and not missing_cache and not f_errors:
            continue
        cells: Dict[str, Any] = {}
        row_hlinks: Dict[str, str] = {}
        row_missing_map: Dict[str, str] = {}
        row_error_map: Dict[str, str] = {}
        for c_idx, h_name in enumerate(headers):
            cells[h_name] = vals.get(c_idx)
            if c_idx in links:
                row_hlinks[h_name] = links[c_idx]
            if c_idx in missing_cache:
                row_missing_map[h_name] = missing_cache[c_idx]
            if c_idx in f_errors:
                row_error_map[h_name] = f_errors[c_idx]
        data_rows.append({
            "row_number": row_num,
            "cells": cells,
            "hyperlinks": row_hlinks,
            "missing_formula_cache": row_missing_map,
            "formula_errors": row_error_map,
        })

    return WorkbookSheetData(
        sheet_name=chosen_name,
        headers=headers,
        rows=data_rows,
        available_sheets=available_sheets,
    )
