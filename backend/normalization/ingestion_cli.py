"""Run catalogue validation against an explicitly supplied local JSON file."""

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

from backend.normalization.ingestion import MAX_RECORDS, dry_run
from backend.normalization.sources import FieldEvidence, RawProductRecord, SourcePolicy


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
        policy = SourcePolicy(**raw_policy)
        raw_records = source["records"]
        if not isinstance(raw_records, list):
            raise ValueError("Source records must be an array")
        count += len(raw_records)
        if count > MAX_RECORDS:
            raise ValueError("Too many local records")
        entries = []
        if {"inspect", "normalize"} <= policy.allowed_operations:
            for item in raw_records:
                values = dict(item)
                values["evidence"] = {
                    name: FieldEvidence(**evidence) for name, evidence in values.get("evidence", {}).items()
                }
                entries.append(RawProductRecord(**values))
        adapters.append(_LocalAdapter(policy, tuple(entries)))
    return adapters


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="local source-policy and record manifest (JSON)")
    parser.add_argument("--publication-licence", help="license proposed for the published output")
    args = parser.parse_args(argv)
    try:
        report = dry_run(_load_manifest(args.manifest), publication_licence=args.publication_licence)
    except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError):
        print("Invalid local ingestion manifest. Check the record limit, source policy, and evidence format.", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
