"""
Command-Line Entry Point for TechWisee Transactional Demo Data Migration (Step 4C).

Commands:
    dry-run           Validate source manifest and preview inserts/conflicts (0 DB writes)
    apply             Transactionally seed demo data into explicitly named target DB
    verify            Verify live DB matches source manifest, trust & quarantines (0 DB writes)
    rollback-preview  Preview eligible seed deletions and external blockers (0 DB writes)
    rollback          Explicitly roll back a specific demo seed run via migrator role
"""

import argparse
import json
import sys
from typing import Any, Dict, List, Optional

from psycopg import Error as DriverError, OperationalError as DriverOperationalError
from sqlalchemy.exc import DisconnectionError, OperationalError, SQLAlchemyError, TimeoutError

from backend.db.config import DatabaseConfigurationError
from backend.demo_migration.manifest import DEMO_SEED_VERSION
from backend.demo_migration.pipeline import (
    DemoMigrationError,
    apply_demo_migration,
    dry_run_demo_migration,
    preview_demo_rollback,
    rollback_demo_migration,
    verify_demo_migration,
)
from backend.exceptions import DataSourceUnavailableError


def _add_connection_args(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument(
        "--target-db",
        default=None,
        help="Expected PostgreSQL database name (verified against SELECT current_database()).",
    )
    subparser.add_argument(
        "--database-url-env",
        default=None,
        choices=(
            "TECHWISEE_DATABASE_URL",
            "TECHWISEE_INGESTION_DATABASE_URL",
            "TECHWISEE_MIGRATION_DATABASE_URL",
            "TECHWISEE_TEST_DATABASE_URL",
        ),
        help="Optional explicit environment variable name providing the PostgreSQL URL.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.demo_migration.cli",
        description="TechWisee Step 4C Transactional Demo Data Migration & Integrity CLI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_dry = sub.add_parser("dry-run", help="Validate source manifest & inspect DB (0 writes).")
    _add_connection_args(p_dry)
    p_dry.add_argument("--seed-version", default=DEMO_SEED_VERSION)

    p_apply = sub.add_parser("apply", help="Apply deterministic demo seed transactionally.")
    p_apply.add_argument(
        "--target-db",
        required=True,
        help="Required explicit PostgreSQL database name to guard against wrong-target writes.",
    )
    p_apply.add_argument(
        "--database-url-env",
        default=None,
        choices=(
            "TECHWISEE_INGESTION_DATABASE_URL",
            "TECHWISEE_MIGRATION_DATABASE_URL",
            "TECHWISEE_TEST_DATABASE_URL",
        ),
        help="Optional URL env var (defaults to TECHWISEE_INGESTION_DATABASE_URL).",
    )
    p_apply.add_argument(
        "--confirm-apply",
        action="store_true",
        help="Explicit confirmation required to write demo seed rows.",
    )
    p_apply.add_argument("--seed-version", default=DEMO_SEED_VERSION)

    p_verify = sub.add_parser("verify", help="Verify migrated PostgreSQL state against manifest (0 writes).")
    _add_connection_args(p_verify)
    p_verify.add_argument("--seed-version", default=DEMO_SEED_VERSION)

    p_rprev = sub.add_parser("rollback-preview", help="Preview eligible rollback deletions & blockers (0 writes).")
    _add_connection_args(p_rprev)
    p_rprev.add_argument("--seed-version", default=DEMO_SEED_VERSION)
    p_rprev.add_argument("--run-key", default=None)

    p_rb = sub.add_parser("rollback", help="Safely roll back a specific demo seed run via migrator role.")
    p_rb.add_argument(
        "--target-db",
        required=True,
        help="Required explicit PostgreSQL database name.",
    )
    p_rb.add_argument(
        "--database-url-env",
        default=None,
        choices=(
            "TECHWISEE_MIGRATION_DATABASE_URL",
            "TECHWISEE_TEST_DATABASE_URL",
        ),
        help="Optional URL env var (defaults to TECHWISEE_MIGRATION_DATABASE_URL).",
    )
    p_rb.add_argument("--seed-version", default=None, help="Explicit seed version to roll back.")
    p_rb.add_argument("--run-key", default=None, help="Explicit ingestion run_key to roll back.")
    p_rb.add_argument(
        "--confirm-rollback",
        action="store_true",
        help="Explicit confirmation required to delete demo seed rows.",
    )

    return parser


def _error_payload(exc: Exception) -> Dict[str, str]:
    # Apply preserves the original exception as its cause after handling the failed transaction.
    failure = exc.__cause__ if isinstance(exc, DemoMigrationError) and exc.__cause__ else exc
    if isinstance(failure, DatabaseConfigurationError):
        return {
            "error": "DatabaseConfigurationError",
            "message": "PostgreSQL connection configuration is missing or invalid.",
        }
    if isinstance(
        failure,
        (DataSourceUnavailableError, OperationalError, DriverOperationalError, DisconnectionError, TimeoutError),
    ):
        return {
            "error": "DatabaseConnectionError",
            "message": "PostgreSQL is unavailable or could not complete the operation. "
            "Check the server and connection settings.",
        }
    if isinstance(failure, (SQLAlchemyError, DriverError)):
        return {
            "error": "DatabaseOperationError",
            "message": "The PostgreSQL operation failed. Check the database schema and role permissions.",
        }
    return {"error": type(exc).__name__, "message": str(exc)}


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        result: Dict[str, Any]
        if args.command == "dry-run":
            from backend.demo_migration.manifest import build_demo_source_manifest

            mf = build_demo_source_manifest(seed_version=args.seed_version)
            result = dry_run_demo_migration(
                target_db=args.target_db,
                database_url_env=args.database_url_env,
                manifest=mf,
            )
            print(json.dumps(result, indent=2, default=str))
            return 2 if result["conflicts"] else 0

        if args.command == "apply":
            from backend.demo_migration.manifest import build_demo_source_manifest

            mf = build_demo_source_manifest(seed_version=args.seed_version)
            result = apply_demo_migration(
                target_db=args.target_db,
                confirm_apply=args.confirm_apply,
                database_url_env=args.database_url_env,
                manifest=mf,
            )
            print(json.dumps(result, indent=2, default=str))
            return 0

        if args.command == "verify":
            from backend.demo_migration.manifest import build_demo_source_manifest

            mf = build_demo_source_manifest(seed_version=args.seed_version)
            result = verify_demo_migration(
                target_db=args.target_db,
                database_url_env=args.database_url_env,
                manifest=mf,
            )
            print(json.dumps(result, indent=2, default=str))
            return 0 if result["ok"] else 2

        if args.command == "rollback-preview":
            result = preview_demo_rollback(
                seed_version=None if args.run_key else args.seed_version,
                run_key=args.run_key,
                target_db=args.target_db,
                database_url_env=args.database_url_env,
            )
            print(json.dumps(result, indent=2, default=str))
            return 0 if result["can_rollback"] else 2

        if args.command == "rollback":
            result = rollback_demo_migration(
                target_db=args.target_db,
                seed_version=args.seed_version,
                run_key=args.run_key,
                confirm_rollback=args.confirm_rollback,
                database_url_env=args.database_url_env,
            )
            print(json.dumps(result, indent=2, default=str))
            return 0

        parser.error(f"Unknown command: {args.command}")
        return 1
    except (DemoMigrationError, ValueError, DataSourceUnavailableError, SQLAlchemyError, DriverError) as exc:
        print(json.dumps(_error_payload(exc), indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
