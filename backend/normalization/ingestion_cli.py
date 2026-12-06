"""Run catalogue validation against an explicitly supplied local JSON file."""

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

from backend.normalization.ingestion import MAX_RECORDS, dry_run
from backend.normalization.sources import (
    ConfigurationReview, FieldEvidence, PermissionDecision, RawProductRecord, RetailListingEvidence, SourcePolicy,
)


@dataclass(frozen=True)
class _LocalAdapter:
    policy: SourcePolicy
    entries: tuple[RawProductRecord, ...]

    def records(self):
        return iter(self.entries)


def _load_manifest(path: Path) -> list[_LocalAdapter]:
    with path.open("rb") as handle:
        raw = handle.read(1_048_577)
    if len(raw) > 1_048_576:
        raise ValueError("Manifest exceeds local validation size limit")
    sources = json.loads(raw)["sources"]
    if not isinstance(sources, list):
        raise ValueError("Manifest sources must be an array")
    adapters, count = [], 0
    for source in sources:
        raw_policy = dict(source["policy"])
        operations = raw_policy["allowed_operations"]
        if not isinstance(operations, list):
            raise ValueError("Policy operations must be an array")
        raw_policy["allowed_operations"] = frozenset(operations)
        raw_policy["permissions"] = {
            use: PermissionDecision(**decision) for use, decision in raw_policy.get("permissions", {}).items()
        }
        policy = SourcePolicy(**raw_policy)
        raw_records = source["records"]
        if not isinstance(raw_records, list):
            raise ValueError("Source records must be an array")
        count += len(raw_records)
        if count > MAX_RECORDS:
            raise ValueError("Too many local records")
        entries = []
        if policy.can_normalize():
            for item in raw_records:
                values = dict(item)
                values["evidence"] = {
                    name: FieldEvidence(**evidence) for name, evidence in values.get("evidence", {}).items()
                }
                if values.get("configuration_review") is not None:
                    review = dict(values["configuration_review"])
                    review["evidence"] = FieldEvidence(**review["evidence"])
                    for name in ("material_fields", "applicable_fields"):
                        fields = review.get(name, [])
                        if not isinstance(fields, list):
                            raise ValueError("Review field lists must be arrays")
                        review[name] = tuple(fields)
                    values["configuration_review"] = ConfigurationReview(**review)
                if values.get("retail_listing") is not None:
                    listing = dict(values["retail_listing"])
                    listing["evidence"] = FieldEvidence(**listing["evidence"])
                    values["retail_listing"] = RetailListingEvidence(**listing)
                entries.append(RawProductRecord(**values))
        adapters.append(_LocalAdapter(policy, tuple(entries)))
    return adapters


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="local source-policy and record manifest (JSON)")
    parser.add_argument("--publication-licence", help="license proposed for the published output")
    parser.add_argument("--fusion", action="store_true", help="review a bounded multi-source fusion plan")
    cache_mode = parser.add_mutually_exclusive_group()
    cache_mode.add_argument("--capture-cache", type=Path, help="retrieve the plan's public inputs into a new cache")
    cache_mode.add_argument("--cache", type=Path, help="replay a cached fusion run without network access")
    parser.add_argument("--recommendation-context", default="{}",
                        help='optional JSON with questionnaire "answers" and "mandatory_flags"')
    args = parser.parse_args(argv)
    try:
        context = json.loads(args.recommendation_context)
        if not isinstance(context, dict) or not context.keys() <= {"answers", "mandatory_flags"}:
            raise ValueError("Invalid recommendation context")
        if any(value is not None and not isinstance(value, dict) for value in context.values()):
            raise ValueError("Invalid recommendation context values")
        if args.fusion:
            from backend.normalization.fusion import capture_sources, fuse, read_json

            if not (args.cache or args.capture_cache):
                raise ValueError("Fusion needs a capture or replay cache")
            plan = read_json(args.manifest)
            base = _load_manifest(args.manifest.parent / plan["base_manifest"]) if plan.get("base_manifest") else []
            cache = (read_json(args.cache) if args.cache else
                     capture_sources(plan["requests"], args.capture_cache))
            report = fuse(base, cache, plan, publication_licence=args.publication_licence, context=context)
        else:
            if args.cache or args.capture_cache:
                raise ValueError("Public cache options require fusion mode")
            report = dry_run(_load_manifest(args.manifest), publication_licence=args.publication_licence,
                             answers=context.get("answers"), mandatory_flags=context.get("mandatory_flags"))
    except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError):
        print("Invalid local ingestion manifest. Check the record limit, source policy, and evidence format.", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
