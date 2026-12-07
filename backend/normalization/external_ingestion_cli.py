"""Preview, stage or explicitly activate reviewed external catalogue records."""

import argparse
import json
from pathlib import Path
import sys

from sqlalchemy.exc import SQLAlchemyError

from backend.db.external_ingestion import ExternalIngestionError, write_catalogue
from backend.demo_migration.pipeline import DemoMigrationError
from backend.normalization.external_catalogue import map_catalogue, mapping_preview
from backend.normalization.fusion import fuse, read_json
from backend.normalization.ingestion import dry_run
from backend.normalization.ingestion_cli import _load_manifest


def _review(args):
    if args.cache is None:
        return dry_run(_load_manifest(args.manifest), publication_licence=args.publication_licence)
    plan = read_json(args.manifest)
    base = plan.get("base_manifest")
    adapters = _load_manifest(args.manifest.parent / base) if base else []
    return fuse(adapters, read_json(args.cache), plan, publication_licence=args.publication_licence)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="local reviewed manifest or cached fusion plan")
    parser.add_argument("--cache", type=Path, help="existing cache for a fusion plan")
    parser.add_argument("--publication-licence", help="applicable licence for the proposed output")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--stage", action="store_true", help="store private evidence and inactive catalogue rows")
    modes.add_argument("--activate", action="store_true", help="activate the latest eligible staged snapshot")
    parser.add_argument("--target-db", help="exact database name for an explicit write operation")
    args = parser.parse_args(argv)
    mode = "stage" if args.stage else "activate" if args.activate else None
    if mode and not args.target_db:
        parser.error("An explicit write mode requires --target-db.")
    if not mode and args.target_db:
        parser.error("--target-db applies only to --stage or --activate.")
    try:
        review = _review(args)
        candidates, unrepresented = map_catalogue(review)
        preview = mapping_preview(candidates, unrepresented)
        preview["denied_sources"] = review.get("denied_sources", [])
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        print(json.dumps({"error": "The local manifest, cache or reviewed catalogue data is invalid."}), file=sys.stderr)
        return 1

    if not mode:
        print(json.dumps(preview, indent=2, ensure_ascii=False))
        return 0
    eligible = preview["can_stage"] if mode == "stage" else preview["can_activate"]
    if not candidates or unrepresented or review.get("denied_sources") or eligible != len(candidates):
        print(json.dumps({**preview, "error": "Write refused because the reviewed batch is incomplete or blocked."},
                         indent=2, ensure_ascii=False), file=sys.stderr)
        return 2
    try:
        result = write_catalogue(candidates, target_db=args.target_db, mode=mode)
    except ExternalIngestionError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    except (DemoMigrationError, SQLAlchemyError, OSError, ValueError):
        print(json.dumps({"error": "External catalogue storage failed. No batch changes were committed."}), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
