"""Preview, stage or explicitly activate reviewed external catalogue records."""

import argparse
import json
from pathlib import Path
import sys

from sqlalchemy.exc import SQLAlchemyError

from backend.db.external_ingestion import (
    ExternalIngestionError,
    preview_external_rollback,
    rollback_external_catalogue,
    write_catalogue,
)
from backend.demo_migration.pipeline import DemoMigrationError
from backend.normalization.external_catalogue import map_catalogue, mapping_preview
from backend.normalization.fusion import fuse, read_json
from backend.normalization.ingestion import dry_run
from backend.normalization.ingestion_cli import _load_manifest
from backend.normalization.public_beta_adapter import build_step6k_review


def _review(args):
    if args.public_beta is not None:
        return build_step6k_review(args.public_beta)
    if args.cache is None:
        return dry_run(_load_manifest(args.manifest), publication_licence=args.publication_licence)
    plan = read_json(args.manifest)
    base = plan.get("base_manifest")
    adapters = _load_manifest(args.manifest.parent / base) if base else []
    return fuse(adapters, read_json(args.cache), plan, publication_licence=args.publication_licence)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", nargs="?", type=Path, help="local reviewed manifest or cached fusion plan")
    parser.add_argument("--public-beta", type=Path, help="derived public-beta integration or resolved directory")
    parser.add_argument("--collector-observations", type=Path, help="private collector evidence envelope")
    parser.add_argument("--synthetic-review", action="store_true", help="review synthetic evidence without staging")
    parser.add_argument("--cache", type=Path, help="existing cache for a fusion plan")
    parser.add_argument("--publication-licence", help="applicable licence for the proposed output")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--stage", action="store_true", help="store private evidence and inactive catalogue rows")
    modes.add_argument("--activate", action="store_true", help="activate the latest eligible staged snapshot")
    modes.add_argument("--rollback-preview", action="store_true", help="preview staged external rollback (0 writes)")
    modes.add_argument("--rollback", action="store_true", help="roll back staged external records via migrator role")
    parser.add_argument("--confirm-rollback", action="store_true", help="explicit confirmation required for --rollback")
    parser.add_argument("--target-db", help="exact database name for an explicit write operation")
    args = parser.parse_args(argv)
    if args.collector_observations is not None or args.synthetic_review:
        if (args.collector_observations is None or not args.synthetic_review or args.manifest or args.public_beta
                or args.cache or args.publication_licence or args.stage or args.activate or args.rollback
                or args.rollback_preview or args.target_db or args.confirm_rollback):
            parser.error("Collector evidence requires its own explicit synthetic review without write flags.")
        from backend.normalization.collector_observations import review_fixture
        try:
            result = review_fixture(args.collector_observations)
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            print(json.dumps({"error": "Invalid private collector evidence envelope."}), file=sys.stderr)
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    if args.manifest is None and args.public_beta is None:
        parser.error("Provide either a manifest path or --public-beta DIR.")
    mode = (
        "stage" if args.stage
        else "activate" if args.activate
        else "rollback-preview" if args.rollback_preview
        else "rollback" if args.rollback
        else None
    )
    if mode in ("stage", "activate", "rollback") and not args.target_db:
        parser.error("An explicit write mode requires --target-db.")
    if mode is None and args.target_db:
        parser.error("--target-db applies only to --stage, --activate, --rollback-preview or --rollback.")
    try:
        review = _review(args)
        candidates, unrepresented = map_catalogue(review)
        preview = mapping_preview(candidates, unrepresented)
        preview["denied_sources"] = review.get("denied_sources", [])
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        print(json.dumps({"error": "The local manifest, cache or reviewed catalogue data is invalid."}), file=sys.stderr)
        return 1

    if mode is None:
        print(json.dumps(preview, indent=2, ensure_ascii=False))
        return 0
    if mode == "rollback-preview":
        try:
            print(json.dumps(preview_external_rollback(candidates, target_db=args.target_db), indent=2))
            return 0
        except (ExternalIngestionError, DemoMigrationError, SQLAlchemyError, OSError, ValueError) as exc:
            print(json.dumps({"error": str(exc)}), file=sys.stderr)
            return 1
    if mode == "rollback":
        try:
            result = rollback_external_catalogue(
                candidates,
                target_db=args.target_db,
                confirm_rollback=args.confirm_rollback,
            )
            print(json.dumps(result, indent=2))
            return 0
        except (ExternalIngestionError, DemoMigrationError, SQLAlchemyError, OSError, ValueError) as exc:
            print(json.dumps({"error": str(exc)}), file=sys.stderr)
            return 2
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
