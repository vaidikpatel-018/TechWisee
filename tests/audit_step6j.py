"""Replay a bounded benchmark sample against the ten saved pilot candidates."""

import argparse
from collections import Counter
import csv
from dataclasses import asdict
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.normalization.benchmark_review import capture_benchmarks, match_observation, replay_benchmarks
from backend.normalization.benchmark_sources import BlenderOpenDataAdapter, MobileInferenceAdapter
from backend.normalization.fusion import read_json
from backend.normalization.ingestion import _permission_report


PILOT = ROOT / "backend/data/pilot"
OUTPUT = PILOT / "benchmark-integration"
REQUESTS = [
    {"adapter": "blender_submission", "key": "49ab4651-fe67-4c62-ac66-c0d90c193596"},
    {"adapter": "blender_summary", "key": "NVIDIA GeForce RTX 5050 Laptop GPU|4.3.0|OPTIX|Windows"},
    {"adapter": "mobile_summary", "key": "Samsung:exynos2400:image_classification_v2"},
    {"adapter": "mobile_summary", "key": "Samsung:exynos2400:image_classification_offline"},
    {"adapter": "mobile_summary", "key": "Qualcomm_Innovation_Center:SD8G3:mobilenetV4:SingleStream"},
]


def _json(data):
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"


def _evaluate(cache, candidates, baseline):
    observations = replay_benchmarks(cache)
    matches = []
    for candidate in candidates:
        for observation in observations:
            status, reason = match_observation(observation, candidate)
            if status != "not_applicable":
                matches.append({"anchor": candidate["anchor"], "source": observation.source_id,
                                "record": observation.record_id, "status": status, "reason": reason})
    coverage = [{
        "anchor": item["anchor"], "model": item["model"], "category": item["category"], "scenario": item["scenario"],
        "configuration_before_pct": item["revised_configuration_pct"],
        "configuration_after_pct": item["revised_configuration_pct"],
        "staged_before_pct": item["revised_staged_pct"], "staged_after_pct": item["revised_staged_pct"],
        "new_features": [], "final_eligible": item["final_eligible"] == "True",
    } for item in baseline]
    if {row["anchor"] for row in coverage} != {entry["anchor"] for entry in candidates} or len(candidates) != 10:
        raise ValueError("Expected the same ten saved Step 6I candidates")
    if len({(row["anchor"], row["scenario"]) for row in coverage}) != len(coverage):
        raise ValueError("Duplicate Step 6I candidate-scenario pair")
    match_counts = Counter(item["status"] for item in matches)
    return {
        "observations": [asdict(item) for item in observations],
        "observations_per_source": dict(Counter(item.source_id for item in observations)),
        "retrieval_failures": cache.get("failures", []),
        "matches": matches,
        "match_totals": {status: match_counts[status] for status in (
            "matched_component", "matched_configuration", "ambiguous", "rejected",
        )},
        "source_permissions": {adapter.policy.source_id: _permission_report(adapter.policy)
                               for adapter in (BlenderOpenDataAdapter, MobileInferenceAdapter)},
        "recommendation_features_added": [],
        "recommendation_assessment": (
            "Zero benchmark observations are linked to a pilot configuration. The laptop questionnaire mentions "
            "Blender and heavy rendering within broader options. The smartphone questionnaire has no option "
            "specific to either sampled on-device inference model."
        ),
        "coverage": coverage,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true", help="retrieve the curated sample once into a fresh cache")
    args = parser.parse_args(argv)
    OUTPUT.mkdir(exist_ok=True)
    cache_path = OUTPUT / "cache.json"
    if args.capture:
        if cache_path.exists():
            parser.error("The benchmark cache already exists. Run offline replay with the saved sample.")
        cache = capture_benchmarks(REQUESTS)
        with cache_path.open("x", encoding="utf-8") as stream:
            stream.write(_json(cache))
    else:
        cache = read_json(cache_path)
    staged = read_json(PILOT / "multi-source-integration/dry-run-1.json")["candidates"]
    with (PILOT / "objective-feature-engineering/coverage.csv").open(encoding="utf-8", newline="") as stream:
        report = _evaluate(cache, staged, list(csv.DictReader(stream)))
    (OUTPUT / "evaluation.json").write_text(_json(report), encoding="utf-8")
    with (OUTPUT / "coverage.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=report["coverage"][0])
        writer.writeheader()
        writer.writerows(report["coverage"])
    print(_json({key: report[key] for key in ("observations_per_source", "retrieval_failures", "match_totals")}), end="")
    print(f"Replayed {len(report['coverage'])} existing candidate-scenario pairs.")


if __name__ == "__main__":
    main()
