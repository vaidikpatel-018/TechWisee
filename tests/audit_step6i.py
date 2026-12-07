"""Evaluate the saved 6G/6H candidates locally with the 6I recommendation policy."""

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.data.compat import configuration_observation
from backend.engine.objective_features import (
    DIMENSION_INPUTS, RESOLUTION_INPUTS, body_volume_cm3, dedicated_vram, native_resolution, pixel_density,
)
from backend.engine.recommender import assess_specification_recommendation
from backend.engine.utility_model import compute_dynamic_weights
from backend.normalization.fusion import fuse, read_json
from backend.normalization.ingestion_cli import _load_manifest


PILOT = ROOT / "backend/data/pilot"
SOURCE = PILOT / "multi-source-integration"
OUTPUT = PILOT / "objective-feature-engineering"
FEATURE_FIELDS = {
    "pixel_density_ppi": (*RESOLUTION_INPUTS, "display_size_in"),
    "native_megapixels": RESOLUTION_INPUTS,
    "body_volume_cm3": DIMENSION_INPUTS,
    "target_screen_fit": ("display_size_in",),
    "lightweight_fit": ("weight_kg",),
    "oled_or_color_fit": ("display_panel_or_finish", "is_oled_or_wide_gamut"),
    "quiet_fit": ("is_quiet",),
    "upgradeable_fit": ("is_upgradeable",),
    "telephoto_fit": ("has_telephoto",),
    "gpu_vram_gb": ("gpu_vram_gb", "gpu"),
}
BUDGET_PROBES = (
    ("strict_budget", {"budget": 150000}, {"budget": True}),
    ("flexible_budget", {"budget": 150000}, {"budget": False}),
)
PROBES = {
    "laptops": (*BUDGET_PROBES,
        ("laptop_battery_10_hours", {"usage": "college", "priority": "battery", "battery_need": "critical"},
         {"battery_need": True}),
        ("laptop_dedicated_gpu", {"usage": "gaming", "graphics": "heavy", "require_dedicated_gpu": True}, {}),
        ("laptop_storage_1_tb", {"storage": "1024"}, {"storage": True}),
        ("laptop_programming_minimums", {"usage": "programming", "ram": "32", "storage": "512",
                                         "screen_size": "medium"}, {"ram": True, "storage": True, "screen_size": True}),
    ),
    "smartphones": (*BUDGET_PROBES,
        ("phone_capacity_4800_mah", {"usage": "battery_work", "battery_need": "critical"}, {"battery_need": True}),
        ("phone_telephoto", {"usage": "photography", "camera_need": "pro", "require_telephoto": True}, {}),
        ("phone_media_minimums", {"usage": "everyday", "display_pref": "large", "storage": "256"},
         {"display_pref": True, "storage": True}),
    ),
}


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(name, rows):
    with (OUTPUT / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def projection(candidate, level):
    row = candidate["consolidated"]
    verified = row["configuration_identity"]["status"] == "verified_configuration"
    values, citations = {}, {}
    if verified or level == "staged":
        for field, value in row["objective_specs"].items():
            for observation in row["field_provenance"].get(field, ()):
                usable = (configuration_observation(observation, value) if verified else
                          observation["selected"] and observation["scope"] == "family")
                if value is not None and usable:
                    values[field], citations[field] = value, observation
    if level == "staged" and not verified:
        family = candidate["family_reference"]
        for field, value in family["fields"].items():
            observation = next(item for item in family["field_provenance"][field] if item["selected"])
            if observation["scope"] == "family":
                values[field], citations[field] = value, observation
    if level == "public":
        approved = set(row["publication"]["approved_fields"])
        values = {field: value for field, value in values.items() if field in approved}
        citations = {field: cite for field, cite in citations.items() if field in approved}
    states = {field: ("missing" if state == "present" and field not in values else state)
              for field, state in row["spec_field_states"].items()}
    states.update(dict.fromkeys(values, "present"))
    product = {"category": row["identity"]["category"], "brand": row["identity"]["brand"], "is_demo": False,
               "objective_specs": values, "spec_field_states": states}
    return product, citations


def inventory(product, citations, component):
    result = {field: {"value": value, "sources": {field: citations[field]}}
              for field, value in product["objective_specs"].items()}
    derived = {
        "native_resolution": (native_resolution(product), RESOLUTION_INPUTS),
        "pixel_density_ppi": (pixel_density(product), FEATURE_FIELDS["pixel_density_ppi"]),
        "body_volume_cm3": (body_volume_cm3(product), DIMENSION_INPUTS),
    }
    if product["category"] == "laptops":
        vram = dedicated_vram(product)
        derived["dedicated_vram_gb"] = (vram, FEATURE_FIELDS["gpu_vram_gb"])
        if vram is not None and vram == component["fields"].get("gpu_vram_gb"):
            result["vram_component_corroboration"] = component["field_provenance"]["gpu_vram_gb"]
    for name, (value, fields) in derived.items():
        if value is not None:
            result[name] = {"value": value, "sources": {field: citations[field] for field in fields if field in citations}}
    return result


def assess(product, citations, answers, flags=None):
    assessment = assess_specification_recommendation(product, answers, flags or {})
    for item in assessment["feature_contributions"]:
        feature = item["feature"]
        item["sources"] = {
            field: citations[field] for field in FEATURE_FIELDS.get(feature, (feature,))
            if field in citations and item["status"] != "unknown_missing"
        }
    return assessment


def coverage_range(values):
    lo, hi = min(values), max(values)
    return f"{lo:.2f}%" if lo == hi else f"{lo:.2f}–{hi:.2f}%"


def markdown(summary, probes):
    rows = [
        "# Step 6I offline pilot",
        "",
        "Evidence coverage measures known questionnaire weight. Configuration eligibility requires 50% evidence "
        "and positive evidence for every active constraint. Final eligibility also requires verified "
        "identity, display permission and enough cleared evidence. Family observations are staging diagnostics.",
        "",
        "## Default questionnaire",
        "",
        "| Candidate | Identity scope | Original configuration | Revised configuration | Original staged | Revised staged |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for item in summary:
        if item["scenario"] == "base_empty":
            rows.append(
                f'| {item["model"]} | {item["scope"]} | {item["original_configuration_pct"]:.2f}% | '
                f'{item["revised_configuration_pct"]:.2f}% | {item["original_staged_pct"]:.2f}% | '
                f'{item["revised_staged_pct"]:.2f}% |'
            )
    rows += ["", "## Previous questionnaire scenarios", "",
             "| Category | Scenario | Original staged | Revised staged | Original verified configurations | "
             "Revised verified configurations | At 50% with constraints | Public |",
             "| --- | --- | ---: | ---: | ---: | ---: | --- | ---: |"]
    by_scenario = defaultdict(list)
    for item in summary:
        by_scenario[item["category"], item["scenario"]].append(item)
    for (category, name), group in by_scenario.items():
        verified = [item for item in group if item["scope"] == "configuration"]
        ranked = sorted((item for item in verified if item["configuration_constraints_and_evidence"]),
                        key=lambda item: (item["configuration_suitability"], item["anchor"]), reverse=True)
        names = ", ".join(item["model"] for item in ranked) or "None"
        rows.append(f'| {category} | {name} | {coverage_range([x["original_staged_pct"] for x in group])} | '
                    f'{coverage_range([x["revised_staged_pct"] for x in group])} | '
                    f'{coverage_range([x["original_configuration_pct"] for x in verified])} | '
                    f'{coverage_range([x["revised_configuration_pct"] for x in verified])} | {names} | '
                    f'{sum(x["final_eligible"] for x in group)} |')
    rows += ["", "## Detailed files", "",
             "- coverage.csv records all ten candidates and every applicable questionnaire scenario.",
             "- weights.csv lists the original and revised normalized weight of every active feature.",
             "- evaluation.json records per-feature utility, contributions, source citations and scope, "
             "plus missing inputs, constraint outcomes, and the identity and rights gate for each result.",
             "- constraints.csv records individual requirement outcomes. Family observations cannot satisfy "
             "configuration requirements. Every candidate has unknown price under both budget policies.",
             f"- {len(summary)} historical candidate-scenario pairs and {len(probes)} probe outcomes were evaluated.", ""]
    return "\n".join(rows)


def main():
    plan = read_json(SOURCE / "plan.json")
    cache = read_json(SOURCE / "cache-final.json")
    saved = read_json(SOURCE / "dry-run-1.json")
    replay = fuse(_load_manifest(SOURCE / plan["base_manifest"]), cache, plan, context={})
    if replay["run_key"] != saved["run_key"] or len(replay["candidates"]) != 10:
        raise ValueError("The replay does not match the ten saved pilot candidates")
    old = {(row["anchor"], row["scenario"]): float(row["after_pct"])
           for row in read_csv(SOURCE / "recommendation-coverage.csv")}
    scenarios = [(row["category"], row["scenario"], json.loads(row["answers"]))
                 for row in read_csv(PILOT / "recommendation-evidence-audit" / "scenario-coverage.csv")]
    outputs, weights, summary, probes = {}, [], [], []
    for category, scenario, answers in scenarios:
        original = compute_dynamic_weights(category, answers)
        revised = compute_dynamic_weights(category, answers, objective=True)
        weights.extend({"category": category, "scenario": scenario, "feature": feature,
                        "original_weight": round(original.get(feature, 0), 9),
                        "revised_weight": round(revised.get(feature, 0), 9)}
                       for feature in sorted(original.keys() | revised.keys()))
    for candidate in replay["candidates"]:
        anchor, row = candidate["anchor"], candidate["consolidated"]
        category, model = row["identity"]["category"], row["identity"]["model"]
        if model.isdecimal() and row["identity"]["brand"]:
            model = f'{row["identity"]["brand"]} {model}'
        verified = row["configuration_identity"]["status"] == "verified_configuration"
        config, config_sources = projection(candidate, "configuration")
        public, public_sources = projection(candidate, "public")
        staged, staged_sources = projection(candidate, "staged")
        results = []
        for scenario_category, name, answers in scenarios:
            if scenario_category != category:
                continue
            historical = old[anchor, name]
            configuration = assess(config, config_sources, answers)
            staging = assess(staged, staged_sources, answers)
            cleared = assess(public, public_sources, answers) if row["publication"]["eligible"] else None
            final_eligible = bool(cleared and not cleared["blockers"])
            summary.append({
                "anchor": anchor, "category": category, "model": model, "scenario": name,
                "scope": "configuration" if verified else "family",
                "original_configuration_pct": historical if verified else 0.0,
                "revised_configuration_pct": round(100 * configuration["evidence_coverage"], 2),
                "original_staged_pct": historical,
                "revised_staged_pct": round(100 * staging["evidence_coverage"], 2),
                "configuration_suitability": configuration["suitability_score"],
                "staged_evidence_only": staging["evidence_eligible"],
                "configuration_evidence_only": configuration["evidence_eligible"],
                "configuration_constraints_and_evidence": verified and not configuration["blockers"],
                "final_eligible": final_eligible,
            })
            results.append({"scenario": name, "answers": answers, "original_staged_coverage_pct": historical,
                            "configuration": configuration, "staged": staging, "cleared": cleared,
                            "final_eligible": final_eligible})
        for name, answers, flags in PROBES[category]:
            public_ok = row["publication"]["eligible"] and not assess(public, public_sources, answers, flags)["blockers"]
            for level, product, citations in (("configuration", config, config_sources), ("staged", staged, staged_sources)):
                assessment = assess(product, citations, answers, flags)
                for constraint in assessment["constraints"]:
                    probes.append({"anchor": anchor, "model": model, "category": category, "probe": name,
                                   "scope": level, **constraint, "evidence_eligible": assessment["evidence_eligible"],
                                   "requirements_pass": assessment["constraints_satisfied"],
                                   "final_eligible": level == "configuration" and public_ok})
        outputs[anchor] = {
            "identity": row["identity"],
            "configuration_identity": row["configuration_identity"]["status"],
            "retail_identity": row["retail_identity_status"],
            "publication": row["publication"],
            "source_permissions": candidate["licences"],
            "configuration_inputs": inventory(config, config_sources, candidate["component_reference"]),
            "staged_inputs": inventory(staged, staged_sources, candidate["component_reference"]),
            "scenarios": results,
        }
    if len(summary) != len(old):
        raise ValueError("The replay is missing a historical candidate-scenario pair")
    OUTPUT.mkdir(exist_ok=True)
    write_csv("coverage.csv", summary)
    write_csv("weights.csv", weights)
    write_csv("constraints.csv", probes)
    (OUTPUT / "evaluation.json").write_text(json.dumps({
        "fusion_run_key": replay["run_key"], "source_records": replay["records_processed"], "candidates": outputs,
    }, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    (OUTPUT / "report.md").write_text(markdown(summary, probes), encoding="utf-8")
    print(f"Evaluated {len(outputs)} candidates and {len(summary)} historical candidate-scenario pairs.")


if __name__ == "__main__":
    main()
