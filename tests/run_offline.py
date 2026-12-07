"""Run repository tests with PostgreSQL connectivity disabled."""

import argparse
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


TESTS = Path(__file__).resolve().parent
POSTGRES_TEST_MODE = "techwisee_postgres_tests"


def _blocked_connection(*args, **kwargs):
    raise AssertionError("Offline tests cannot open a PostgreSQL connection.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-p", "--pattern", default="test*.py")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    sys.path.insert(0, str(TESTS.parent))

    with (
        patch.dict(sys._xoptions, {POSTGRES_TEST_MODE: "offline"}),
        patch.dict(os.environ, {"TECHWISEE_STORAGE_BACKEND": "memory", "TECHWISEE_TEST_DATABASE_URL": ""}),
        patch("psycopg.Connection.connect", new=_blocked_connection),
        patch("psycopg.AsyncConnection.connect", new=_blocked_connection),
        patch("psycopg.connect", new=_blocked_connection),
    ):
        suite = unittest.defaultTestLoader.discover(str(TESTS), pattern=args.pattern)
        result = unittest.TextTestRunner(verbosity=2 if args.verbose else 1).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
