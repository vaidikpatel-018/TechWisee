"""
Command-line utility for normalizing an Excel product workbook into JSON and validation reports.

Usage:
    python -m backend.normalization.cli backend/data/pilot/Book.xlsx
    python -m backend.normalization.cli path/to/file.xlsx --output-dir path/to/output --strict
"""

import argparse
import os
import sys
from typing import List, Optional

from backend.normalization.pipeline import normalize_workbook, write_pilot_outputs
from backend.normalization.xlsx_reader import WorkbookReadError


DEFAULT_OUTPUT_DIR = os.path.join("backend", "data", "pilot", "output")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Normalize and validate a TechWisee Excel product workbook (read-only on source)."
    )
    parser.add_argument("excel_path", help="Path to source .xlsx workbook")
    parser.add_argument(
        "--sheet",
        default=None,
        help="Optional worksheet name (defaults to first sheet)",
    )
    parser.add_argument(
        "--output-dir",
        default=DEFAULT_OUTPUT_DIR,
        help=f"Output directory for normalized JSON and validation reports (default: {DEFAULT_OUTPUT_DIR})",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero (code 2) if validation errors or rejected records are found.",
    )
    args = parser.parse_args(argv)

    if not os.path.isfile(args.excel_path):
        print(f"Error: workbook not found at {args.excel_path}", file=sys.stderr)
        return 1

    try:
        result = normalize_workbook(args.excel_path, sheet_name=args.sheet)
    except WorkbookReadError as exc:
        print(f"Error reading workbook: {exc}", file=sys.stderr)
        return 1

    written = write_pilot_outputs(result, args.output_dir)
    counts = result["validation_report"]["summary"]["counts"]

    print(
        f"Processed {counts['total_rows_processed']} rows | "
        f"Normalized: {counts['successfully_normalized']} | "
        f"Flagged: {counts['flagged_records']} | "
        f"Rejected: {counts['rejected_records']} | "
        f"Errors: {counts['total_errors']}, Warnings: {counts['total_warnings']}, Info: {counts['total_info']}"
    )
    for label, path in written.items():
        print(f"  {label}: {path}")

    if args.strict and (counts["total_errors"] > 0 or counts["rejected_records"] > 0):
        print(
            f"Strict validation failed: {counts['total_errors']} error(s), "
            f"{counts['rejected_records']} rejected record(s).",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
