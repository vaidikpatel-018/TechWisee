"""Build the derived Step 8E integration package from public-beta-resolved without mutating source exports."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import copy
import csv
import json
from pathlib import Path
import shutil
from typing import Any, Dict, List, Mapping, Optional, Tuple
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from backend.categories.spec_schemas import get_category_schema
from backend.normalization.public_beta_adapter import (
    DEFAULT_PUBLIC_BETA_DIR,
    RESOLVED_PUBLIC_BETA_DIR,
    _apply_reviewed_measurement,
    _refresh_required_specs,
)


INTEGRATION_PUBLIC_BETA_DIR = DEFAULT_PUBLIC_BETA_DIR.with_name("public-beta-integration")

_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_HYPERLINK_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"

_PUBLISHER_POLICY_GROUPS: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    (
        "indian_retailer_listing",
        "Retailer product pages and SKU listings (facts observable; catalogue copy, prices & photos restricted)",
        (
            "croma.com", "computechstore.in", "flipkart.com", "bajaao.com", "reliancedigital.in",
            "elitehubs.com", "amazon.in", "vijaysales.com", "mdcomputers.in", "vedantcomputers.com",
            "primeabgb.com", "sclgaming.in", "theaudio.co", "theaudiostore.in", "headphonezone.in",
            "designinfo.in", "fotocentreindia.com", "imagex.in", "tanotis.com", "sangeethamobiles.com",
            "poorvika.com", "jiomart.com", "tatacliq.com",
        ),
    ),
    (
        "oem_brand_or_support",
        "Manufacturer spec sheets, support docs & Indian brand stores (technical measurements vs marketing copy/images)",
        (
            "sony.co.in", "sony.com", "in.store.asus.com", "asus.com", "jbl.com", "in.jbl.com",
            "in.canon", "canon.co.in", "razer.com", "playstation.com", "samsung.com", "news.samsung.com",
            "logitech.com", "logitechg.com", "support.logi.com", "lenovo.com", "store.lenovo.com",
            "psref.lenovo.com", "mi.com", "shopatsc.com", "shure.com", "content-files.shure.com",
            "marshall.com", "nikon.co.in", "oneplus.in", "apple.com", "support.apple.com",
            "dell.com", "hp.com", "acer.com", "store.acer.com", "msi.com", "in.msi.com",
            "benq.com", "lg.com", "in.sennheiser-hearing.com", "sennheiser.com", "audio-technica.com",
            "bose.com", "boseindia.com", "oppo.com", "vivo.com", "realme.com", "motorola.in",
            "iqoo.com", "nothing.tech", "store.google.com", "fujifilm-x.com", "panasonic.com",
            "elgato.com", "rode.com", "hyperx.com", "keychron.com", "keychron.in", "corsair.com",
            "steelseries.com", "zebronics.com", "boat-lifestyle.com", "noise.in", "portronics.com",
            "tcl.com", "hisense-india.com", "toshibatv-in.com", "xbox.com", "nintendo.com",
        ),
    ),
    (
        "independent_or_editorial_review",
        "Third-party review & measurement publications (copyrighted evaluations; quotes/scores withheld)",
        ("rtings.com", "notebookcheck.net", "gsmarena.com", "dpreview.com"),
    ),
)


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _normalize_provenance_observations(raw_obs: Any) -> List[Dict[str, Any]]:
    if isinstance(raw_obs, list):
        return [copy.deepcopy(item) for item in raw_obs if isinstance(item, dict)]
    if isinstance(raw_obs, dict):
        return [copy.deepcopy(raw_obs)]
    return []


def _ensure_supplemental_qualifiers(product: Dict[str, Any]) -> None:
    if product["id"] == "TW-IN-SPE-9F7CC6E2":
        supp = product.setdefault("supplemental_facts", {})
        supp["watts_rms_measurement_qualifier"] = (
            "Minimum RMS output power at 4 ohms, 100 Hz-15 kHz, <= 1% THD (Sony FCC Reference Guide)"
        )
    elif product["id"] == "TW-IN-MIC-136C4761":
        supp = product.setdefault("supplemental_facts", {})
        supp["weight_g_measurement_qualifier"] = (
            "Logitech M171 M-R0060 mass including single AA battery (70.5 g official specification)"
        )


def _collect_source_product_links(
    products: List[Dict[str, Any]],
    sidecar_products: Mapping[str, Dict[str, Any]],
) -> Dict[str, Dict[str, List[str]]]:
    """Return {source_id: {product_id: [fields_or_reference_tags]}} preserving insertion order."""
    links: Dict[str, Dict[str, List[str]]] = defaultdict(lambda: defaultdict(list))

    def _add(sid: Optional[str], pid: str, tag: str) -> None:
        if sid and tag not in links[sid][pid]:
            links[sid][pid].append(tag)

    for p in products:
        pid = p["id"]
        pe = sidecar_products.get(pid, {})
        for field_name, obs in (pe.get("fields") or {}).items():
            if isinstance(obs, dict):
                _add(obs.get("source_id"), pid, field_name)
        for field_name, obs_list in (p.get("field_provenance") or {}).items():
            for obs in _normalize_provenance_observations(obs_list):
                _add(obs.get("source_id"), pid, field_name)
        if p.get("source_id"):
            _add(p["source_id"], pid, "primary_source")
        if p.get("price_source_id"):
            _add(p["price_source_id"], pid, "price_inr")

    return links


def _patch_cell_value(cell: ET.Element, value: Any) -> None:
    for child in list(cell):
        cell.remove(child)
    if value is None or value == "":
        cell.attrib.pop("t", None)
        return
    val_el = ET.SubElement(cell, f"{{{_NS_MAIN}}}v")
    if isinstance(value, bool):
        cell.attrib["t"] = "b"
        val_el.text = "1" if value else "0"
    elif isinstance(value, (int, float)):
        cell.attrib["t"] = "n"
        val_el.text = str(value)
    else:
        cell.attrib["t"] = "str"
        val_el.text = str(value)


def _patch_row_cells(root: ET.Element, match_col_b: str, updates: Mapping[str, Any]) -> bool:
    for row in root.findall(f".//{{{_NS_MAIN}}}row"):
        cells = {c.attrib["r"].rstrip("0123456789"): c for c in row}
        b_cell = cells.get("B")
        if b_cell is not None and (b_cell.findtext(f"{{{_NS_MAIN}}}v") == match_col_b):
            for col, val in updates.items():
                if col in cells:
                    _patch_cell_value(cells[col], val)
            return True
    return False


def _repair_xlsx_workbook(
    src_xlsx: Path,
    dst_xlsx: Path,
    products: List[Dict[str, Any]],
    sources: Mapping[str, Dict[str, Any]],
    sidecar_products: Mapping[str, Dict[str, Any]],
    image_records: Mapping[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """Repair Dashboard/Master/Mice/Speakers cells and add all omitted canonical sources to Sheet 15."""
    ET.register_namespace("", _NS_MAIN)
    ET.register_namespace("x", _NS_MAIN)
    ET.register_namespace("r", _NS_REL)

    products_by_id = {p["id"]: p for p in products}
    m171 = products_by_id["TW-IN-MIC-136C4761"]
    xb100 = products_by_id["TW-IN-SPE-9F7CC6E2"]
    links = _collect_source_product_links(products, sidecar_products)
    url_to_pids: Dict[str, List[str]] = defaultdict(list)
    for p in products:
        for url in p.get("source_urls") or []:
            if p["id"] not in url_to_pids[url]:
                url_to_pids[url].append(p["id"])

    with ZipFile(src_xlsx, "r") as zin:
        contents = {name: zin.read(name) for name in zin.namelist()}

    # 1. Dashboard (sheet1.xml) static completeness totals for Speakers & All Categories
    sh1 = ET.fromstring(contents["xl/worksheets/sheet1.xml"])
    _patch_row_cells(
        sh1,
        "10 Dec 2026 (Step 8C)    •    India    /    240 products. Private completion export; publication gates preserved.",
        {"B": "10 Dec 2026 (Step 8E)    •    India    /    240 products. Derived integration export; publication gates preserved."},
    )
    _patch_row_cells(sh1, "Speakers", {"D": 17, "F": 77, "H": 0.9625})
    _patch_row_cells(sh1, "All Categories", {"D": 233, "F": 1193, "H": round(1193 / 1200, 6)})
    contents["xl/worksheets/sheet1.xml"] = ET.tostring(sh1, encoding="utf-8", xml_declaration=True)

    # 2. Master (sheet2.xml) row for Sony SRS-XB100
    sh2 = ET.fromstring(contents["xl/worksheets/sheet2.xml"])
    _patch_row_cells(
        sh2,
        "TW-IN-SPE-9F7CC6E2",
        {"I": xb100["required_present"], "K": "Complete", "S": None},
    )
    contents["xl/worksheets/sheet2.xml"] = ET.tostring(sh2, encoding="utf-8", xml_declaration=True)

    # 3. Mice (sheet10.xml) row for Logitech M171
    sh10 = ET.fromstring(contents["xl/worksheets/sheet10.xml"])
    _patch_row_cells(
        sh10,
        "TW-IN-MIC-136C4761",
        {"H": m171["objective_specs"]["weight_g"]},
    )
    contents["xl/worksheets/sheet10.xml"] = ET.tostring(sh10, encoding="utf-8", xml_declaration=True)

    # 4. Speakers (sheet12.xml) row for Sony SRS-XB100
    sh12 = ET.fromstring(contents["xl/worksheets/sheet12.xml"])
    _patch_row_cells(
        sh12,
        "TW-IN-SPE-9F7CC6E2",
        {"I": xb100["objective_specs"]["watts_rms"], "Q": None},
    )
    contents["xl/worksheets/sheet12.xml"] = ET.tostring(sh12, encoding="utf-8", xml_declaration=True)

    # 5. Source evidence (sheet15.xml + rels) — ensure all 619 canonical source IDs exist
    sh15 = ET.fromstring(contents["xl/worksheets/sheet15.xml"])
    rels15 = ET.fromstring(contents["xl/worksheets/_rels/sheet15.xml.rels"])
    sheet_data = sh15.find(f"{{{_NS_MAIN}}}sheetData")
    hyperlinks_el = sh15.find(f"{{{_NS_MAIN}}}hyperlinks")
    if hyperlinks_el is None:
        hyperlinks_el = ET.SubElement(sh15, f"{{{_NS_MAIN}}}hyperlinks")

    existing_pair_rows: Dict[Tuple[str, str], ET.Element] = {}
    existing_sids = set()
    max_row_idx = 6
    for row in sheet_data.findall(f"{{{_NS_MAIN}}}row"):
        r_idx = int(row.attrib["r"])
        max_row_idx = max(max_row_idx, r_idx)
        if r_idx < 7:
            continue
        cells = {c.attrib["r"].rstrip("0123456789"): c for c in row}
        pid = cells.get("B").findtext(f"{{{_NS_MAIN}}}v") if cells.get("B") is not None else ""
        sid = cells.get("D").findtext(f"{{{_NS_MAIN}}}v") if cells.get("D") is not None else ""
        if sid:
            existing_sids.add(sid)
            existing_pair_rows[(pid or "", sid)] = cells

    # Update reviewed measurement fields on existing rows if present
    for pid, sid, add_field in (
        ("TW-IN-MIC-136C4761", "S65dd5db3a1", "weight_g"),
        ("TW-IN-SPE-9F7CC6E2", "S3ec7a7d642", "watts_rms"),
    ):
        row_cells = existing_pair_rows.get((pid, sid))
        if row_cells is not None and "I" in row_cells:
            cur = row_cells["I"].findtext(f"{{{_NS_MAIN}}}v") or ""
            parts = [item.strip() for item in cur.split(",") if item.strip()]
            if add_field not in parts:
                parts.append(add_field)
                _patch_cell_value(row_cells["I"], ", ".join(parts))

    max_link_num = 0
    for rel in rels15.findall(f"{{{_NS_PKG_REL}}}Relationship"):
        rid = rel.attrib.get("Id", "")
        if rid.startswith("rIdLink") and rid[7:].isdigit():
            max_link_num = max(max_link_num, int(rid[7:]))

    omitted_sids = sorted(set(sources.keys()) - existing_sids)
    added_rows: List[Dict[str, str]] = []
    next_row_idx = max_row_idx + 1

    def _append_source_row(pid: str, sid: str, fields_text: str) -> None:
        nonlocal next_row_idx, max_link_num
        src = sources[sid]
        prod = products_by_id.get(pid) if pid else None
        style_b = "29" if next_row_idx % 2 == 1 else "30"
        style_data = "11" if next_row_idx % 2 == 1 else "12"

        row_el = ET.SubElement(sheet_data, f"{{{_NS_MAIN}}}row", {"r": str(next_row_idx)})
        img_note = ""
        if prod is not None:
            img = image_records.get(pid, {})
            if img.get("license") and "Wikimedia" in str(img.get("attribution_requirement", "")):
                img_note = f"Wikimedia {img['license']} candidate"

        col_values: Tuple[Tuple[str, str, Optional[str]], ...] = (
            ("B", style_b, pid or None),
            ("C", style_data, prod["name"] if prod else None),
            ("D", style_data, sid),
            ("E", style_data, src.get("publisher") or None),
            ("F", style_data, src.get("source_type") or None),
            ("G", style_data, src.get("review_date") or None),
            ("H", style_data, "Open source" if src.get("url") else None),
            ("I", style_data, fields_text),
            ("J", style_data, "Unresolved" if src.get("reuse_status") == "unresolved" else str(src.get("reuse_status") or "Unresolved")),
            ("K", style_data, img_note or None),
        )
        for col, st, val in col_values:
            c_el = ET.SubElement(row_el, f"{{{_NS_MAIN}}}c", {"r": f"{col}{next_row_idx}", "s": st})
            if val is not None:
                c_el.attrib["t"] = "str"
                v_el = ET.SubElement(c_el, f"{{{_NS_MAIN}}}v")
                v_el.text = str(val)

        if src.get("url"):
            max_link_num += 1
            rid = f"rIdLink{max_link_num}"
            ET.SubElement(
                rels15,
                f"{{{_NS_PKG_REL}}}Relationship",
                {
                    "Id": rid,
                    "Type": _HYPERLINK_TYPE,
                    "Target": src["url"],
                    "TargetMode": "External",
                },
            )
            ET.SubElement(
                hyperlinks_el,
                f"{{{_NS_MAIN}}}hyperlink",
                {"ref": f"H{next_row_idx}", f"{{{_NS_REL}}}id": rid},
            )
        added_rows.append({"row": str(next_row_idx), "product_id": pid, "source_id": sid, "fields": fields_text})
        next_row_idx += 1

    for sid in omitted_sids:
        prod_links = links.get(sid)
        if prod_links:
            for pid in sorted(prod_links):
                _append_source_row(pid, sid, ", ".join(prod_links[pid]))
        else:
            url_pids = url_to_pids.get(sources[sid].get("url", ""), [])
            if url_pids:
                for pid in sorted(url_pids):
                    _append_source_row(pid, sid, "catalogue source_urls reference")
            else:
                _append_source_row("", sid, "Canonical source register entry (unmapped reference)")

    ET.register_namespace("", _NS_PKG_REL)
    contents["xl/worksheets/sheet15.xml"] = ET.tostring(sh15, encoding="utf-8", xml_declaration=True)
    contents["xl/worksheets/_rels/sheet15.xml.rels"] = ET.tostring(rels15, encoding="utf-8", xml_declaration=True)

    with ZipFile(dst_xlsx, "w", compression=ZIP_DEFLATED) as zout:
        for name, blob in contents.items():
            zout.writestr(name, blob)

    return {
        "omitted_sources_repaired": len(omitted_sids),
        "added_source_rows": len(added_rows),
        "total_canonical_sources": len(sources),
        "added_row_samples": added_rows[:10],
    }


def _classify_publisher_policy(publisher: str, source_type: str) -> Tuple[str, str]:
    pub_low = (publisher or "").strip().casefold()
    for policy_group, rationale, domains in _PUBLISHER_POLICY_GROUPS:
        if pub_low in domains:
            return policy_group, rationale
    if source_type == "retailer":
        return (
            "indian_retailer_listing",
            "Retailer product pages and SKU listings (facts observable; catalogue copy, prices & photos restricted)",
        )
    if source_type == "brand_or_brand_store":
        return (
            "oem_brand_or_support",
            "Manufacturer spec sheets, support docs & Indian brand stores (technical measurements vs marketing copy/images)",
        )
    return (
        "independent_or_editorial_review",
        "Third-party review & measurement publications (copyrighted evaluations; quotes/scores withheld)",
    )


def build_source_reuse_summary(sources: Mapping[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Group canonical sources by publisher & policy class without over-claiming reuse clearance."""
    by_publisher: Dict[str, Dict[str, Any]] = {}
    group_counts: Counter[str] = Counter()
    for sid, src in sorted(sources.items()):
        pub = src.get("publisher") or "unknown"
        stype = src.get("source_type") or "unknown"
        group_name, group_note = _classify_publisher_policy(pub, stype)
        group_counts[group_name] += 1
        bucket = by_publisher.setdefault(
            pub,
            {
                "publisher": pub,
                "source_types": Counter(),
                "policy_group": group_name,
                "policy_summary": group_note,
                "reuse_statuses": Counter(),
                "source_count": 0,
                "sample_source_ids": [],
                "cleared_for_public_display": False,
                "cleared_for_redistribution": False,
                "required_action": (
                    "Obtain publisher terms / written feed agreement or separate uncopyrightable "
                    "factual specification table with independent multi-source verification."
                ),
            },
        )
        bucket["source_types"][stype] += 1
        bucket["reuse_statuses"][src.get("reuse_status") or "unresolved"] += 1
        bucket["source_count"] += 1
        if len(bucket["sample_source_ids"]) < 5:
            bucket["sample_source_ids"].append(sid)

    publishers_sorted = []
    for pub_info in by_publisher.values():
        pub_info["source_types"] = dict(pub_info["source_types"])
        pub_info["reuse_statuses"] = dict(pub_info["reuse_statuses"])
        publishers_sorted.append(pub_info)
    publishers_sorted.sort(key=lambda item: (-item["source_count"], item["publisher"]))

    return {
        "total_canonical_sources": len(sources),
        "distinct_publishers": len(publishers_sorted),
        "policy_group_counts": dict(group_counts),
        "reuse_status_counts": dict(Counter(src.get("reuse_status") or "unresolved" for src in sources.values())),
        "legal_separation_principles": {
            "independently_established_factual_specs": (
                "Objective numeric measurements (e.g. RAM, storage, dimensions, rated mass, RMS output) may be "
                "factual, but verbatim manufacturer copy, editorial prose, images and compiled retailer feeds "
                "remain protected unless explicitly cleared."
            ),
            "retailer_price_observations": (
                "Static HTML price extracts stay unverified snapshot observations; sustainable live pricing "
                "requires authorized affiliate/retailer APIs or direct partner price feeds."
            ),
            "copyrighted_descriptions_and_reviews": (
                "Excluded across all 240 external candidates (`rating=None`, `review_count=None`, no copied descriptions)."
            ),
            "product_photographs": (
                "Commercial retailer/OEM images remain blocked; only independently audited Wikimedia Commons "
                "open-license photos matching exact SKU identity & ShareAlike/CC-BY terms may be served."
            ),
        },
        "publishers": publishers_sorted,
    }


def build_integration_package(
    source_dir: Path = RESOLVED_PUBLIC_BETA_DIR,
    output_dir: Path = INTEGRATION_PUBLIC_BETA_DIR,
) -> Dict[str, Any]:
    """Create the derived Step 8E integration package cleanly in `output_dir`."""
    raw_products = json.loads((source_dir / "techwisee_catalogue.json").read_text(encoding="utf-8"))
    sidecar = json.loads((source_dir / "field_provenance.json").read_text(encoding="utf-8"))
    image_perms = json.loads((source_dir / "image_permissions.json").read_text(encoding="utf-8"))
    sources = copy.deepcopy(sidecar["sources"])
    sidecar_products = copy.deepcopy(sidecar["products"])
    image_by_id = {item["product_id"]: item for item in image_perms["records"]}

    changelog_rows: List[Dict[str, str]] = []
    products: List[Dict[str, Any]] = []
    stale_states_reconciled = 0
    measurement_promotions = 0

    for raw in raw_products:
        rec = copy.deepcopy(raw)
        pid = rec["id"]
        schema = get_category_schema(rec["category"], external=True)
        prev_specs = copy.deepcopy(rec["objective_specs"])
        prev_states = copy.deepcopy(rec["spec_field_states"])

        _apply_reviewed_measurement(rec, sources)
        _ensure_supplemental_qualifiers(rec)
        _refresh_required_specs(rec)

        for field_key in sorted(rec["objective_specs"].keys() | prev_specs.keys()):
            if rec["objective_specs"].get(field_key) != prev_specs.get(field_key):
                measurement_promotions += 1
                changelog_rows.append({
                    "change_type": "reviewed_measurement_materialized",
                    "product_id": pid,
                    "field_or_target": field_key,
                    "before": _csv_cell(prev_specs.get(field_key)),
                    "after": _csv_cell(rec["objective_specs"].get(field_key)),
                    "source_id": (
                        next((o["source_id"] for o in _normalize_provenance_observations(rec["field_provenance"].get(field_key)) if o.get("selected")), "")
                    ),
                    "notes": f"Promoted reviewed exact measurement ({prev_states.get(field_key)} -> {rec['spec_field_states'].get(field_key)}) with original qualifiers.",
                })

        pe = sidecar_products[pid]
        old_sidecar_states = dict(pe.get("states") or {})
        reconciled_states = copy.deepcopy(rec["spec_field_states"])
        for key in sorted(old_sidecar_states.keys() | reconciled_states.keys()):
            if old_sidecar_states.get(key) != reconciled_states.get(key):
                stale_states_reconciled += 1
                changelog_rows.append({
                    "change_type": "provenance_state_reconciled",
                    "product_id": pid,
                    "field_or_target": f"states.{key}",
                    "before": _csv_cell(old_sidecar_states.get(key)),
                    "after": _csv_cell(reconciled_states.get(key)),
                    "source_id": (
                        next((o.get("source_id", "") for o in _normalize_provenance_observations(rec["field_provenance"].get(key)) if o.get("selected", True)), "")
                    ),
                    "notes": "Aligned provenance sidecar states map with reconciled catalogue spec_field_states.",
                })
        pe["states"] = reconciled_states

        pe["objective_specs"] = {
            key: _normalize_provenance_observations(obs)
            for key, obs in (rec.get("field_provenance") or {}).items()
        }
        rec["field_provenance"] = copy.deepcopy(pe["objective_specs"])
        products.append(rec)

    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Catalogue JSON
    (output_dir / "techwisee_catalogue.json").write_text(
        json.dumps(products, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    # 2. Reconciled field provenance JSON
    reconciled_sidecar = {
        "review_date": sidecar.get("review_date"),
        "integration_step": "step-8e",
        "derived_from": str(source_dir.name),
        "sources": sources,
        "products": sidecar_products,
    }
    (output_dir / "field_provenance.json").write_text(
        json.dumps(reconciled_sidecar, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    # 3. CSV preserving resolved header schema
    with (source_dir / "techwisee_catalogue.csv").open("r", encoding="utf-8-sig", newline="") as fh:
        csv_headers = csv.DictReader(fh).fieldnames or []
    with (output_dir / "techwisee_catalogue.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=csv_headers)
        writer.writeheader()
        for p in products:
            flat = {**p, **p["objective_specs"]}
            writer.writerow({col: _csv_cell(flat.get(col)) for col in csv_headers})

    # 4. Repaired Excel workbook
    xlsx_report = _repair_xlsx_workbook(
        source_dir / "techwisee_catalogue.xlsx",
        output_dir / "techwisee_catalogue.xlsx",
        products,
        sources,
        sidecar_products,
        image_by_id,
    )
    for item in xlsx_report["added_row_samples"]:
        pass
    # Log every omitted source repair cleanly in the changelog
    links = _collect_source_product_links(products, sidecar_products)
    with ZipFile(source_dir / "techwisee_catalogue.xlsx") as zsrc:
        sh15_orig = ET.fromstring(zsrc.read("xl/worksheets/sheet15.xml"))
        orig_sids = {
            c.findtext(f"{{{_NS_MAIN}}}v")
            for row in sh15_orig.findall(f".//{{{_NS_MAIN}}}row")
            if int(row.attrib["r"]) >= 7
            for c in row
            if c.attrib["r"].startswith("D") and c.findtext(f"{{{_NS_MAIN}}}v")
        }
    for sid in sorted(set(sources.keys()) - orig_sids):
        changelog_rows.append({
            "change_type": "workbook_source_evidence_added",
            "product_id": ",".join(sorted(links.get(sid, {}).keys())),
            "field_or_target": "sheet15.Source evidence",
            "before": "omitted_from_sheet15",
            "after": "listed_with_hyperlink",
            "source_id": sid,
            "notes": f"Added omitted canonical source ({sources[sid].get('publisher')}) to workbook Source evidence tab.",
        })

    # 5. Image permissions & source reuse summary
    shutil.copy2(source_dir / "image_permissions.json", output_dir / "image_permissions.json")
    reuse_summary = build_source_reuse_summary(sources)
    (output_dir / "source_reuse_summary.json").write_text(
        json.dumps(reuse_summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    # 6. Machine-readable changelog
    with (output_dir / "catalogue_changelog.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        ch_fields = ["change_type", "product_id", "field_or_target", "before", "after", "source_id", "notes"]
        writer = csv.DictWriter(fh, fieldnames=ch_fields)
        writer.writeheader()
        writer.writerows(changelog_rows)

    summary = {
        "source_dir": str(source_dir),
        "output_dir": str(output_dir),
        "products": len(products),
        "complete_products": sum(not p["missing_required"] for p in products),
        "required_present": sum(p["required_present"] for p in products),
        "required_slots": sum(p["required_total"] for p in products),
        "measurement_promotions_materialized": measurement_promotions,
        "stale_sidecar_states_reconciled": stale_states_reconciled,
        "workbook": xlsx_report,
        "canonical_sources": len(sources),
        "distinct_publishers": reuse_summary["distinct_publishers"],
        "changelog_entries": len(changelog_rows),
    }
    (output_dir / "integration_manifest.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=RESOLVED_PUBLIC_BETA_DIR)
    parser.add_argument("--output-dir", type=Path, default=INTEGRATION_PUBLIC_BETA_DIR)
    args = parser.parse_args()
    print(json.dumps(build_integration_package(args.source_dir, args.output_dir), indent=2))
