"""Read-only Step 8D audit of both local exports and private recommendation evidence."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import sys
from xml.etree import ElementTree
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.categories.registry import CATEGORIES
from backend.categories.spec_schemas import get_category_schema
from backend.engine.recommender import recommend_diagnostic_products
from backend.normalization.public_beta_adapter import (
    DEFAULT_PUBLIC_BETA_DIR,
    RESOLVED_PUBLIC_BETA_DIR,
    build_step6k_review,
)
from backend.repositories.provider import create_public_beta_preview_repositories
from step2b_baseline_fixtures import STEP2C_EXPECTED_BASELINES


AS_OF = date(2026, 12, 10)
SCENARIOS = [
    (category, "category baseline", {}, {})
    for category in CATEGORIES if category != "laptops"
] + [
    ("laptops", "Gaming ₹70,000", {"usage": "gaming", "budget": 70000}, {}),
    ("televisions", "TV ₹40,000", {"budget": 40000}, {}),
    ("headphones", "Headphones ₹5,000", {"budget": 5000}, {}),
    ("keyboards", "Keyboard ₹5,000", {"budget": 5000}, {}),
    ("mice", "Mouse ₹1,000", {"budget": 1000}, {}),
    ("microphones", "USB mic ₹15,000", {"connection": "usb", "budget": 15000}, {"connection": True}),
]
FROZEN_SCENARIOS = [
    (category, f"frozen questionnaire {idx}", answers, flags)
    for idx, (category, answers, flags, *_expected) in enumerate(STEP2C_EXPECTED_BASELINES, 1)
] + [next(scenario for scenario in SCENARIOS if scenario[1] == "Gaming ₹70,000")]
WITHHELD_PHOTOS = {
    "TW-IN-SMA-76B8B5F9": "Exact Titanium Jetblack finish unverified. The original returned HTTP 429.",
    "TW-IN-SMA-EC361BA3": "Photo shows Nebula Noir. The catalogue variant is Astral Trail.",
    "TW-IN-SMA-A499C76E": "Photo shows Peony. The catalogue variant is Obsidian.",
    "TW-IN-CAM-2FE8022E": "Black EOS R50 body verified. The bundled 18–45 mm lens is unconfirmed.",
    "TW-IN-CAM-5C2D771E": "Rear view omits the 24–70 mm lens for this kit.",
    "TW-IN-CAM-7DACA357": "The Z8 is depicted with an attached 24–70 mm f/2.8 lens. The listing is body-only.",
    "TW-IN-MIC-A5E12273": "The photographed unit is dark. The catalogue variant is Pale Gray.",
    "TW-IN-GAM-822FE066": "The exact controller hardware revision remains unresolved.",
    "TW-IN-GAM-985B27FF": "The USB-C cable bundle is unconfirmed.",
}


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def fingerprint(directory):
    return {
        file.relative_to(directory).as_posix(): sha256(file.read_bytes()).hexdigest()
        for file in sorted(directory.rglob("*")) if file.is_file()
    }


def _sheet_rows(book, number):
    xml = ElementTree.fromstring(book.read(f"xl/worksheets/sheet{number}.xml"))
    rows = {}
    for row in xml.findall(".//{*}row"):
        cells = {}
        for cell in row:
            col = cell.attrib["r"].rstrip("0123456789")
            val = cell.findtext("{*}v")
            kind = cell.get("t")
            if kind == "inlineStr":
                val = "".join(item.text or "" for item in cell.iterfind(".//{*}t"))
            elif val is not None and kind == "b":
                val = val == "1"
            elif val is not None and kind in (None, "n"):
                val = float(val)
            cells[col] = val
        rows[int(row.attrib["r"])] = cells
    headers = rows[6]
    return [{header: values.get(col) for col, header in headers.items()} for idx, values in rows.items() if idx >= 7]


def _audit_workbook(directory, products, sources):
    mismatches = []
    with ZipFile(directory / "techwisee_catalogue.xlsx") as book:
        master = _sheet_rows(book, 2)
        category_rows = [row for number in range(3, 15) for row in _sheet_rows(book, number)]
        if Counter(row["Product ID"] for row in master) != Counter(products.keys()):
            mismatches.append("Master product IDs")
        if Counter(row["Product ID"] for row in category_rows) != Counter(products.keys()):
            mismatches.append("Category tab product IDs")
        checks = {
            "Product": "name", "Brand": "brand", "Listed model": "model_number",
            "Retail SKU": "retailer_sku", "Indian configuration": "configuration",
            "Filled": "required_present", "Required": "required_total", "Price (INR)": "price_inr",
            "Price type": "price_type", "Availability": "availability",
            "Main source": "source_id", "Price source": "price_source_id",
        }
        for row in master + category_rows:
            pid = row["Product ID"]
            product = products[pid]
            for label, value in row.items():
                key = checks.get(label)
                spec = label.removeprefix("* ")
                if key:
                    expect = product[key]
                elif spec in product["spec_field_states"]:
                    expect = product["objective_specs"].get(spec)
                    if product["spec_field_states"][spec] == "not_applicable":
                        expect = "N/A"
                else:
                    continue
                if value != expect:
                    mismatches.append((pid, label, value, expect))
        selected = defaultdict(list)
        for row in _sheet_rows(book, 16):
            if row["Decision"] == "Selected":
                selected[row["Product ID"]].append(
                    (row["INR"], row["Basis"], row["Reviewed"], row["Source ID"])
                )
        for pid, p in products.items():
            if p["price_inr"] is not None and (
                p["price_inr"], p["price_type"], p["price_observation_date"], p["price_source_id"]
            ) not in selected[pid]:
                mismatches.append((pid, "Price evidence selection"))
        source_rows = {row["Source ID"] for row in _sheet_rows(book, 15)}
        return {
            "mismatch_count": len(mismatches), "mismatches": mismatches,
            "source_ids_listed": len(source_rows & sources.keys()),
            "canonical_sources_omitted": len(sources.keys() - source_rows),
            "unknown_source_ids": sorted(source_rows - sources.keys()),
        }


def audit_export(directory):
    data = _json(directory / "techwisee_catalogue.json")
    sidecar = _json(directory / "field_provenance.json")
    products = {p["id"]: p for p in data}
    sources = sidecar["sources"]
    stats = Counter()
    references = set()
    issues = []
    csv_mismatches = []
    with (directory / "techwisee_catalogue.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if Counter(row["id"] for row in rows) != Counter(products.keys()):
        csv_mismatches.append("Product IDs")
    for row in rows:
        record = products[row["id"]]
        flattened = {**record, **record["objective_specs"]}
        for key, value in row.items():
            expected = flattened.get(key)
            if isinstance(expected, bool):
                actual = {"true": True, "false": False}.get(value.lower())
            elif isinstance(expected, (list, dict, int, float)):
                actual = json.loads(value) if value else None
            else:
                actual = value or None
            if actual != expected:
                csv_mismatches.append((row["id"], key, actual, expected))
    for p in data:
        pid = p["id"]
        provenance = sidecar["products"][pid]
        schema = get_category_schema(p["category"], external=True)
        states = p["spec_field_states"]
        specs = p["objective_specs"]
        required = schema.required_keys()
        missing = [key for key in required if states.get(key) != "present"]
        for key in required:
            if states.get(key) == "present" and schema.classify_value(key, specs.get(key)) != "present":
                issues.append((pid, key, "required value outside schema"))
        if (missing, len(required) - len(missing), len(required)) != (
            p["missing_required"], p["required_present"], p["required_total"]
        ):
            issues.append((pid, "required summary"))
        stats["complete_products"] += not missing
        stats["required_present"] += len(required) - len(missing)
        stats["required_slots"] += len(required)
        optional = schema.field_map().keys() - set(required)
        stats["optional_slots"] += len(optional)
        stats["optional_present"] += sum(states.get(key) == "present" for key in optional)
        stats["mouse_polling_present"] += p["category"] == "mice" and states.get("polling_hz") == "present"
        stats["active_or_approved"] += bool(p["is_active"] or p["publication_eligible"])
        stats["state_sidecar_stale_records"] += provenance["states"] != states
        stats["state_sidecar_stale_fields"] += sum(provenance["states"].get(key) != states.get(key)
                                                   for key in provenance["states"].keys() | states.keys())
        normalized = {
            key: values if isinstance(values, list) else [values]
            for key, values in provenance["objective_specs"].items()
        }
        if normalized != p["field_provenance"]:
            issues.append((pid, "objective provenance sidecar mismatch"))
        for key, value in specs.items():
            if value is not None and not any(
                obs.get("selected", True) and obs.get("normalized_value") == value
                for obs in normalized.get(key, [])
            ):
                issues.append((pid, key, "selected observation missing"))
        observations = [item for items in normalized.values() for item in items] + list(provenance["fields"].values())
        references.update(obs["source_id"] for obs in observations if obs.get("source_id"))
        references.update(p[key] for key in ("source_id", "price_source_id") if p.get(key))
        if p["price_inr"] is not None:
            price_provenance = provenance["fields"]["price_inr"]
            if (price_provenance["normalized_value"], price_provenance["source_id"]) != (
                p["price_inr"], p["price_source_id"]
            ):
                issues.append((pid, "price provenance mismatch"))
    image_file = directory / "image_permissions.json"
    image_records = _json(image_file)["records"] if image_file.is_file() else []
    stats.update({
        "products": len(data), "unique_ids": len(products), "canonical_sources": len(sources),
        "unique_canonical_urls": len({source["url"] for source in sources.values()}),
        "unresolved_sources": sum(src["reuse_status"] == "unresolved" for src in sources.values()),
        "sidecar_ids_match": sidecar["products"].keys() == products.keys(),
    })
    return {
        **stats, "category_counts": Counter(p["category"] for p in data),
        "price_types": Counter(p["price_type"] or "missing" for p in data),
        "price_conditionality": Counter(p.get("price_conditionality") or "unspecified" for p in data),
        "price_evidence_tiers": Counter(p.get("price_evidence_tier") or "unspecified" for p in data),
        "availability": Counter(p["availability"] for p in data),
        "image_permissions": Counter(item["permission_status"] for item in image_records),
        "image_permission_ids_match": not image_records or Counter(item["product_id"] for item in image_records) == Counter(products.keys()),
        "missing_canonical_ids": sorted(references - sources.keys()),
        "missing_canonical_urls": sorted({url for p in data for url in p["source_urls"]}
                                         - {src["url"] for src in sources.values()}),
        "provenance_issues": issues,
        "csv_mismatch_count": len(csv_mismatches), "csv_mismatches": csv_mismatches,
        "workbook": _audit_workbook(directory, products, sources),
    }


def run_audit():
    exports = {}
    reports = defaultdict(list)
    frozen_reports = defaultdict(list)
    readiness = []
    product_ids = []
    for directory in (DEFAULT_PUBLIC_BETA_DIR, RESOLVED_PUBLIC_BETA_DIR):
        exports[directory.name] = audit_export(directory)
        resolved = directory == RESOLVED_PUBLIC_BETA_DIR
        repos = create_public_beta_preview_repositories(resolved=resolved)
        products = {p["id"]: p for p in repos.products.list_all()}
        product_ids.append(list(products))
        exports[directory.name]["preview_complete"] = sum(not p["missing_required"] for p in products.values())
        exports[directory.name]["preview_required_present"] = sum(p["required_present"] for p in products.values())
        exports[directory.name]["quarantined"] = sum(bool(p["quarantine"]) for p in products.values())
        exports[directory.name]["local_photos"] = sum(bool(p["image_attribution"]) for p in products.values())
        evidence = defaultdict(list)
        for report, scenarios in ((reports, SCENARIOS), (frozen_reports, FROZEN_SCENARIOS)):
            replay_scenarios(repos, directory.name, scenarios, report, evidence if report is reports else None)
        if not resolved:
            continue
        review = build_step6k_review(directory)
        image_permissions = {item["product_id"]: item["permission_status"]
                             for item in _json(directory / "image_permissions.json")["records"]}
        for entry in review["candidates"]:
            p = products[entry["original_product_id"]]
            readiness.append(assess_readiness(p, entry, review["source_permissions"], evidence[p["id"]],
                                             image_permissions[p["id"]]))
    return {
        "as_of": AS_OF.isoformat(), "ids_preserved": product_ids[0] == product_ids[1],
        "exports": exports, "scenarios": reports, "frozen_questionnaire_scenarios": frozen_reports,
        "readiness": readiness,
        "research_sha256": {d.name: fingerprint(d) for d in (DEFAULT_PUBLIC_BETA_DIR, RESOLVED_PUBLIC_BETA_DIR)},
    }


def replay_scenarios(repos, dataset, scenarios, report, evidence):
    for category, label, answers, flags in scenarios:
        result = recommend_diagnostic_products(category, answers, flags, limit=20, as_of_date=AS_OF, repositories=repos)
        records = result["diagnostic_recommendations"] + result["partial_evidence_candidates"]
        if evidence is not None:
            for p in records:
                evidence[p["id"]].append({
                    "scenario": label, "coverage": p["evidence_coverage"],
                    "suitability_eligible": p["spec_suitability_eligible"],
                    "price_status": p["indicative_budget"]["status"],
                })
            for stage in ("quarantined", "failed_spec_constraints"):
                for p in result["excluded_candidates"][stage]:
                    evidence[p["id"]].append({
                        "scenario": label, "coverage": None, "suitability_eligible": False,
                        "exclusion": stage, "reasons": p["reasons"],
                    })
        report[dataset].append({
            "category": category, "label": label, "answers": answers, "flags": flags,
            **result["summary"],
            "ranked_matches": [p["id"] for p in result["diagnostic_recommendations"]],
            "ranked_partial": [p["id"] for p in result["partial_evidence_candidates"]],
            "indicative_matches": [p["id"] for p in result["diagnostic_recommendations"]
                                   if p["indicative_budget"]["indicative_price_compatible"] is True and "budget" in answers],
            "quarantined_ids": [p["id"] for p in result["excluded_candidates"]["quarantined"]],
        })


def assess_readiness(p, entry, source_permissions, evidence, image_permission):
    observed = p["price_observation_date"]
    source_ids = sorted(set(entry["sources_contributing"]) | {
        sid for sid in (entry["price_source_id"], entry["anchor"].split(":", 1)[0]) if sid
    })
    return {
        "id": p["id"], "category": p["category"], "model": p["model"],
        "reviewed_identity": entry["configuration_identity"]["status"],
        "exact_retail_variant_verified": entry["retail_identity_status"] == "exact_variant",
        "required_present": p["required_present"], "required_total": p["required_total"],
        "missing_required": p["missing_required"], "scenario_evidence": evidence,
        "sources": [
            {"id": sid, "reuse_status": source_permissions[sid]["licence"],
             **{operation: source_permissions[sid]["decisions"][operation]["status"]
                for operation in ("public_display", "redistribution")}}
            for sid in source_ids
        ],
        "price": {key: p[key] for key in ("price_inr", "mrp_inr", "price_type", "price_observation_date",
                                         "price_evidence_tier", "price_conditionality", "price_retailer",
                                         "availability", "availability_checked")},
        "observation_age_days": (AS_OF - date.fromisoformat(observed)).days if observed else None,
        "current_price_or_stock_verified": False,
        "photo": p["image_attribution"],
        "image_permission_status": image_permission,
        "image_review": WITHHELD_PHOTOS.get(p["id"], "Local display approved" if p["image_attribution"]
                                          else "Category placeholder"),
        "open_conflicts": p["quarantine"], "publication_blockers": p["publication_blockers"],
        "private_browsing": True, "private_comparison": True,
        "public_browsing": entry["eligibility"]["search_and_discovery"]["eligible"],
        "public_comparison": entry["eligibility"]["specification_comparison"]["eligible"],
        "public_recommendations": entry["eligibility"]["personalized_recommendations"]["eligible"],
        "public_activation": entry["publication"]["eligible"] and entry["is_active"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and any(args.output.resolve().is_relative_to(directory.resolve())
                           for directory in (DEFAULT_PUBLIC_BETA_DIR, RESOLVED_PUBLIC_BETA_DIR)):
        parser.error("Write audit output outside the original and resolved research directories.")
    result = run_audit()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    else:
        print(json.dumps(result, indent=2, ensure_ascii=True))
