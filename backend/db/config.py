"""
Environment-Based Database Configuration & Credential Safety Helpers (Step 4B).

Strictly isolates role-specific connection configuration:
- Flask web runtime reads ONLY `TECHWISEE_STORAGE_BACKEND`, `TECHWISEE_DATABASE_URL`
  (or split `TECHWISEE_PG*` variables), and pool/timeout settings—never elevated
  migration or ingestion URLs.
- Explicit `"postgres"` configuration fails closed when missing or invalid and never
  silently falls back to in-memory demonstration data or SQLite substitutes.
"""

from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Dict, Mapping, Optional

from sqlalchemy.engine import URL, make_url

from backend.exceptions import DataSourceUnavailableError

VALID_STORAGE_BACKENDS = ("memory", "postgres")
DEFAULT_STORAGE_BACKEND = "memory"

_CREDENTIAL_URI_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^:/@\s]+:)[^@\s]+(@)")
_DEFAULT_DOTENV_PATH = Path(__file__).resolve().parents[2] / ".env"
_DOTENV_LOADED = False


def load_dotenv_file(
    dotenv_path: Optional[os.PathLike[str] | str] = None,
    *,
    override: bool = False,
) -> Dict[str, str]:
    """
    Parse a local `.env` file using stdlib Python and apply variables to `os.environ`.

    Preserves pre-existing environment variables unless `override=True`.
    Never logs or returns credential diagnostics verbatim; safe no-op if absent.
    """
    target = Path(dotenv_path) if dotenv_path is not None else _DEFAULT_DOTENV_PATH
    if not target.is_file():
        return {}
    loaded: Dict[str, str] = {}
    with target.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            if not key:
                continue
            val = val.strip()
            if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
                val = val[1:-1]
            elif "#" in val:
                val = val.split("#", 1)[0].strip()
            loaded[key] = val
            if override:
                os.environ[key] = val
            else:
                os.environ.setdefault(key, val)
    return loaded


def ensure_dotenv_loaded() -> None:
    """Load repository `.env` once per process without re-injecting cleared test environments."""
    global _DOTENV_LOADED
    if not _DOTENV_LOADED:
        load_dotenv_file()
        _DOTENV_LOADED = True


class DatabaseConfigurationError(DataSourceUnavailableError, ValueError):
    """Raised when configured PostgreSQL environment parameters are invalid or missing."""


@dataclass(frozen=True)
class DatabaseConfig:
    """Validated immutable configuration for Flask read-only PostgreSQL runtime."""

    url: URL
    pool_size: int = 5
    max_overflow: int = 10
    pool_timeout_sec: int = 5
    pool_recycle_sec: int = 1800
    statement_timeout_ms: int = 5000
    sslmode: Optional[str] = None

    @property
    def masked_url(self) -> str:
        return self.url.render_as_string(hide_password=True)


def mask_database_url(raw_url: str | URL | None) -> str:
    """Mask any embedded password in a database URL before logging or reporting errors."""
    if raw_url is None:
        return "<unset>"
    if isinstance(raw_url, URL):
        return raw_url.render_as_string(hide_password=True)
    text = str(raw_url).strip()
    if not text:
        return "<empty>"
    try:
        return make_url(text).render_as_string(hide_password=True)
    except Exception:
        return _CREDENTIAL_URI_RE.sub(r"\1***\2", text)


def _normalize_postgresql_url(raw_url: str, *, label: str) -> URL:
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise DatabaseConfigurationError(f"{label} must be configured with a PostgreSQL URL.")
    try:
        parsed = make_url(raw_url.strip())
    except Exception as exc:
        raise DatabaseConfigurationError(
            f"Malformed {label} ({mask_database_url(raw_url)})."
        ) from exc

    driver = (parsed.drivername or "").lower()
    if driver in ("postgres", "postgresql", "postgresql+psycopg"):
        return parsed.set(drivername="postgresql+psycopg")

    raise DatabaseConfigurationError(
        f"Unsupported SQL dialect {parsed.drivername!r} for {label}; only PostgreSQL "
        f"(postgresql+psycopg://) is supported (SQLite and other engines are rejected)."
    )


def _parse_positive_int(
    env: Mapping[str, str],
    key: str,
    default: int,
    *,
    minimum: int = 1,
) -> int:
    raw = env.get(key)
    if raw is None or not str(raw).strip():
        return default
    try:
        val = int(str(raw).strip())
    except ValueError as exc:
        raise DatabaseConfigurationError(f"{key} must be an integer >= {minimum}.") from exc
    if val < minimum:
        raise DatabaseConfigurationError(f"{key} must be an integer >= {minimum}.")
    return val


def resolve_storage_backend(environ: Optional[Mapping[str, str]] = None) -> str:
    """Resolve explicit storage backend ('memory' by default or 'postgres')."""
    env = os.environ if environ is None else environ
    raw = env.get("TECHWISEE_STORAGE_BACKEND")
    if raw is None or not str(raw).strip():
        return DEFAULT_STORAGE_BACKEND
    normalized = str(raw).strip().lower()
    if normalized not in VALID_STORAGE_BACKENDS:
        raise DatabaseConfigurationError(
            f"Invalid TECHWISEE_STORAGE_BACKEND={raw!r}; expected 'memory' or 'postgres'."
        )
    return normalized


def load_runtime_database_config(environ: Optional[Mapping[str, str]] = None) -> DatabaseConfig:
    """
    Build validated runtime PostgreSQL configuration for the read-only Flask app.
    Does not consult migration or ingestion credential environment variables.
    """
    env = os.environ if environ is None else environ
    raw_url = (env.get("TECHWISEE_DATABASE_URL") or "").strip()

    if raw_url:
        url = _normalize_postgresql_url(raw_url, label="TECHWISEE_DATABASE_URL")
    else:
        host = (env.get("TECHWISEE_PGHOST") or "").strip()
        database = (env.get("TECHWISEE_PGDATABASE") or "").strip()
        username = (env.get("TECHWISEE_PGUSER") or "").strip()
        password = env.get("TECHWISEE_PGPASSWORD")
        raw_port = (env.get("TECHWISEE_PGPORT") or "").strip()

        if not (host and database and username):
            raise DatabaseConfigurationError(
                "PostgreSQL backend is enabled, but TECHWISEE_DATABASE_URL (or "
                "TECHWISEE_PGHOST, TECHWISEE_PGDATABASE, TECHWISEE_PGUSER) is not configured."
            )
        port = 5432
        if raw_port:
            try:
                port = int(raw_port)
            except ValueError as exc:
                raise DatabaseConfigurationError("TECHWISEE_PGPORT must be an integer port.") from exc
            if port <= 0 or port > 65535:
                raise DatabaseConfigurationError("TECHWISEE_PGPORT must be between 1 and 65535.")

        url = URL.create(
            drivername="postgresql+psycopg",
            username=username,
            password=password if password is not None and password != "" else None,
            host=host,
            port=port,
            database=database,
        )

    sslmode = (env.get("TECHWISEE_DB_SSLMODE") or "").strip() or None
    if sslmode and "sslmode" not in url.query:
        url = url.update_query_dict({"sslmode": sslmode})

    return DatabaseConfig(
        url=url,
        pool_size=_parse_positive_int(env, "TECHWISEE_DB_POOL_SIZE", 5, minimum=1),
        max_overflow=_parse_positive_int(env, "TECHWISEE_DB_MAX_OVERFLOW", 10, minimum=0),
        pool_timeout_sec=_parse_positive_int(env, "TECHWISEE_DB_POOL_TIMEOUT", 5, minimum=1),
        pool_recycle_sec=_parse_positive_int(env, "TECHWISEE_DB_POOL_RECYCLE", 1800, minimum=30),
        statement_timeout_ms=_parse_positive_int(env, "TECHWISEE_DB_STATEMENT_TIMEOUT_MS", 5000, minimum=100),
        sslmode=sslmode,
    )


def load_migration_database_url(environ: Optional[Mapping[str, str]] = None) -> URL:
    """Resolve PostgreSQL URL for Alembic DDL migrations (`TECHWISEE_MIGRATION_DATABASE_URL`)."""
    env = os.environ if environ is None else environ
    raw = (env.get("TECHWISEE_MIGRATION_DATABASE_URL") or "").strip()
    if not raw:
        raise DatabaseConfigurationError(
            "TECHWISEE_MIGRATION_DATABASE_URL must be set explicitly to run Alembic migrations "
            "with least-privilege migrator credentials."
        )
    return _normalize_postgresql_url(raw, label="TECHWISEE_MIGRATION_DATABASE_URL")


def load_ingestion_database_url(environ: Optional[Mapping[str, str]] = None) -> URL:
    """Resolve PostgreSQL URL for authorized ingestion jobs (`TECHWISEE_INGESTION_DATABASE_URL`)."""
    env = os.environ if environ is None else environ
    raw = (env.get("TECHWISEE_INGESTION_DATABASE_URL") or "").strip()
    if not raw:
        raise DatabaseConfigurationError(
            "TECHWISEE_INGESTION_DATABASE_URL must be set explicitly for ingestion scripts."
        )
    return _normalize_postgresql_url(raw, label="TECHWISEE_INGESTION_DATABASE_URL")


def load_test_database_url(environ: Optional[Mapping[str, str]] = None) -> Optional[URL]:
    """Return disposable PostgreSQL test URL (`TECHWISEE_TEST_DATABASE_URL`) or None if unconfigured."""
    env = os.environ if environ is None else environ
    raw = (env.get("TECHWISEE_TEST_DATABASE_URL") or "").strip()
    if not raw:
        return None
    return _normalize_postgresql_url(raw, label="TECHWISEE_TEST_DATABASE_URL")


ensure_dotenv_loaded()
