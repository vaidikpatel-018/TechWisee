"""Connection guards shared by the destructive PostgreSQL integration fixtures."""

from contextlib import closing, contextmanager
import os
import sys
from typing import Callable, Iterator
from unittest import SkipTest

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Connection, Engine, URL

from run_offline import POSTGRES_TEST_MODE
from backend.db.config import (
    DatabaseConfigurationError,
    load_ingestion_database_url,
    load_runtime_database_config,
    load_test_database_url,
)

TEST_DATABASE = "techwisee_test"
MIGRATOR = "techwisee_migrator"
READ_ONLY = "techwisee_app_ro"
INGEST = "techwisee_ingest"

_ROUTING_OPTIONS = {"host", "hostaddr", "port", "dbname", "database", "user", "password", "service"}
_IDENTITY_SQL = """
    SELECT pg_catalog.current_database(), current_user, session_user,
           pg_catalog.inet_server_addr()::text, pg_catalog.inet_server_port(),
           pg_catalog.pg_postmaster_start_time(), oid
    FROM pg_catalog.pg_database
    WHERE datname = pg_catalog.current_database()
"""


class UnsafeTestDatabaseError(RuntimeError):
    """The test fixture cannot establish a safe PostgreSQL target."""


def _endpoint(url: URL) -> tuple[str, int]:
    if (
        url.drivername != "postgresql+psycopg"
        or not url.host
        or "," in url.host
        or "/" in url.host
        or _ROUTING_OPTIONS.intersection(url.query)
        or os.environ.get("PGHOSTADDR")
        or os.environ.get("PGSERVICE")
    ):
        raise UnsafeTestDatabaseError("Use a direct PostgreSQL TCP test URL with one explicit host.")
    return url.host.lower(), url.port if url.port is not None else 5432


def _validate_url(url: URL, role: str) -> tuple[str, int]:
    if url.database != TEST_DATABASE:
        raise UnsafeTestDatabaseError("PostgreSQL tests require the exact database name techwisee_test.")
    if url.username != role:
        raise UnsafeTestDatabaseError(f"PostgreSQL test URL must use the {role} role.")
    return _endpoint(url)


def _read_identity(dbapi_conn, role: str) -> tuple:
    try:
        with dbapi_conn.cursor() as cursor:
            cursor.execute(_IDENTITY_SQL)
            identity = cursor.fetchone()
        dbapi_conn.rollback()
    except Exception:
        raise UnsafeTestDatabaseError(f"Could not read PostgreSQL test identity for {role}.") from None

    if not identity or identity[0] != TEST_DATABASE:
        raise UnsafeTestDatabaseError("The connected PostgreSQL database is not techwisee_test.")
    if identity[1:3] != (role, role):
        raise UnsafeTestDatabaseError(f"The connected PostgreSQL role is not {role}.")
    if any(value is None for value in identity[3:]):
        raise UnsafeTestDatabaseError("Could not establish the PostgreSQL test server and database identity.")
    return identity[3:]


def _probe(url: URL, role: str) -> tuple:
    try:
        engine = create_engine(url, connect_args={"connect_timeout": 5})
        try:
            with closing(engine.raw_connection()) as conn:
                return _read_identity(conn, role)
        finally:
            engine.dispose()
    except UnsafeTestDatabaseError:
        raise
    except Exception:
        raise UnsafeTestDatabaseError(f"Could not connect to PostgreSQL test database as {role}.") from None


def load_verified_test_database(*, verify_roles: bool = False) -> "VerifiedTestDatabase":
    if sys._xoptions.get(POSTGRES_TEST_MODE) != "live":
        raise SkipTest(f"PostgreSQL fixtures require python -X {POSTGRES_TEST_MODE}=live.")
    try:
        admin_url = load_test_database_url()
        if admin_url is None:
            raise SkipTest("TECHWISEE_TEST_DATABASE_URL is not configured.")
        _validate_url(admin_url, MIGRATOR)
        if verify_roles:
            return VerifiedTestDatabase(
                admin_url,
                read_only_url=load_runtime_database_config().url,
                ingest_url=load_ingestion_database_url(),
            )
    except DatabaseConfigurationError:
        raise UnsafeTestDatabaseError("Invalid or missing PostgreSQL test connection configuration.") from None
    return VerifiedTestDatabase(admin_url)


class VerifiedTestDatabase:
    """Verify every role before setup, then check each engine checkout against that identity."""

    def __init__(self, admin_url: URL, *, read_only_url: URL | None = None, ingest_url: URL | None = None):
        endpoint = _validate_url(admin_url, MIGRATOR)
        admin_url = admin_url.set(port=endpoint[1])
        self._urls = {MIGRATOR: admin_url}
        for role, source_url in ((READ_ONLY, read_only_url), (INGEST, ingest_url)):
            if source_url is not None:
                url = source_url.set(database=TEST_DATABASE)
                if _validate_url(url, role) != endpoint:
                    raise UnsafeTestDatabaseError(f"The {role} test URL points to a different PostgreSQL host or port.")
                self._urls[role] = url.set(port=endpoint[1])

        self._identity = _probe(admin_url, MIGRATOR)
        for role, url in self._urls.items():
            if role != MIGRATOR:
                self._require_same_identity(_probe(url, role))

    def url_for(self, role: str) -> URL:
        return self._urls[role]

    def _require_same_identity(self, identity: tuple) -> None:
        if identity != self._identity:
            raise UnsafeTestDatabaseError("PostgreSQL test connections reached different servers or databases.")

    def check_url(self, url: URL) -> None:
        if self._urls.get(url.username) != url:
            raise UnsafeTestDatabaseError("PostgreSQL test engine requested an unverified URL.")

    def guard_engine(self, engine: Engine) -> Engine:
        self.check_url(engine.url)
        role = engine.url.username

        def check_checkout(dbapi_conn, _record, _proxy):
            self._require_same_identity(_read_identity(dbapi_conn, role))

        event.listen(engine, "checkout", check_checkout)
        return engine

    @contextmanager
    def migration_engine(self, factory: Callable, url: URL, **kwargs):
        # The Step 4C pipeline opens independent engines, including in worker threads.
        self.check_url(url)
        with factory(url, **kwargs) as engine:
            yield self.guard_engine(engine)


@contextmanager
def alembic_test_connection(config, engine: Engine) -> Iterator[Connection]:
    """Bind Alembic to the guarded connection so it cannot resolve a fallback URL."""
    with engine.connect().execution_options(isolation_level="READ COMMITTED") as conn:
        config.attributes["connection"] = conn
        try:
            yield conn
        finally:
            del config.attributes["connection"]


def restore_test_role_grants(conn: Connection) -> None:
    """Restore object grants on the verified migrator connection after Alembic upgrade."""
    writable = ", ".join(f"public.{table}" for table in (
        "categories", "brands", "product_families", "product_variants", "product_evaluations",
        "retailers", "retailer_offers", "data_sources", "ingestion_runs", "field_provenance",
        "quarantine_records",
    ))
    history = "public.price_observations"
    tables = f"{writable}, {history}"
    gtin = "public.fn_is_valid_gs1_gtin14(character)"
    with conn.begin():
        analytics = conn.execute(text("SELECT pg_catalog.to_regrole('techwisee_analytics') IS NOT NULL")).scalar_one()
        readers = f"{READ_ONLY}, techwisee_analytics" if analytics else READ_ONLY
        roles = f"{readers}, {INGEST}"
        for statement in (
            f"GRANT USAGE ON SCHEMA public TO {roles}",
            f"REVOKE ALL ON TABLE public.alembic_version, {tables} FROM PUBLIC, {roles}",
            f"GRANT SELECT ON TABLE {tables} TO {readers}",
            f"GRANT SELECT, INSERT, UPDATE ON TABLE {writable} TO {INGEST}",
            f"GRANT SELECT, INSERT ON TABLE {history} TO {INGEST}",
            f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC, {roles}",
            f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {INGEST}",
            f"REVOKE ALL ON FUNCTION {gtin} FROM PUBLIC, {roles}",
            f"GRANT EXECUTE ON FUNCTION {gtin} TO {roles}",
        ):
            conn.execute(text(statement))
