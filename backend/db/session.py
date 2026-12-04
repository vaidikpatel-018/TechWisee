"""
SQLAlchemy Engine, Bounded Pooling & Read-Only Snapshot Session Lifecycle (Step 4B).

Guarantees:
- Bounded pool (`pool_pre_ping=True`, `pool_size`, `max_overflow`, `pool_recycle`,
  per-statement timeout via PostgreSQL options).
- Read requests execute in `REPEATABLE READ` + `READ ONLY` transactions so multi-query
  Flask handlers observe a single coherent database snapshot without sharing Session
  instances globally across threads or requests.
- Flask `teardown_appcontext` unconditionally rolls back and closes request-scoped
  sessions, returning pooled connections cleanly even when routes abort with errors.
- Connection failures raise `DataSourceUnavailableError` with password-masked messages.
"""

from contextlib import contextmanager
import logging
from typing import Any, Dict, Iterator, Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from backend.db.config import DatabaseConfig, mask_database_url
from backend.exceptions import DataSourceUnavailableError

logger = logging.getLogger(__name__)

SESSION_FLASK_G_KEY = "_techwisee_ro_db_session"


def create_readonly_engine(config: DatabaseConfig) -> Engine:
    """Create a bounded PostgreSQL Engine enforcing REPEATABLE READ + READ ONLY execution."""
    options = f"-c statement_timeout={config.statement_timeout_ms} -c default_transaction_read_only=on"
    connect_args: Dict[str, Any] = {"options": options}
    if "connect_timeout" not in config.url.query:
        connect_args["connect_timeout"] = config.pool_timeout_sec
    try:
        return create_engine(
            config.url,
            pool_pre_ping=True,
            pool_size=config.pool_size,
            max_overflow=config.max_overflow,
            pool_timeout=config.pool_timeout_sec,
            pool_recycle=config.pool_recycle_sec,
            isolation_level="REPEATABLE READ",
            execution_options={
                "isolation_level": "REPEATABLE READ",
                "postgresql_readonly": True,
            },
            connect_args=connect_args,
            future=True,
        )
    except Exception as exc:
        raise DataSourceUnavailableError(
            f"Unable to initialize PostgreSQL engine ({config.masked_url})."
        ) from exc


class ReadOnlySessionManager:
    """
    Coordinates request-scoped and standalone read-only SQLAlchemy sessions cleanly.

    Inside an active Flask request, a single Session is bound lazily to `flask.g` inside
    one `REPEATABLE READ` + `READ ONLY` snapshot and released cleanly via `teardown_appcontext`.
    Outside a Flask request (CLI scripts / unit calls), each call gets its own short
    read-only Session closed immediately on exit.
    """

    def __init__(self, engine: Engine, masked_url: Optional[str] = None) -> None:
        self._engine = engine
        self._masked_url = masked_url or mask_database_url(engine.url)
        self._session_factory = sessionmaker(
            bind=engine,
            class_=Session,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )

    @property
    def engine(self) -> Engine:
        return self._engine

    @property
    def masked_url(self) -> str:
        return self._masked_url

    def _open_readonly_session(self) -> Session:
        session = self._session_factory()
        try:
            session.connection(
                execution_options={
                    "isolation_level": "REPEATABLE READ",
                    "postgresql_readonly": True,
                }
            )
            return session
        except Exception:
            try:
                session.rollback()
            finally:
                session.close()
            raise

    @contextmanager
    def read_session(self) -> Iterator[Session]:
        """Yield a snapshot-consistent read-only Session, never swallowing DB outages."""
        try:
            from flask import g, has_request_context

            in_request = has_request_context()
        except ImportError:
            g = None  # type: ignore[assignment]
            in_request = False

        if in_request and g is not None:
            existing: Optional[Session] = getattr(g, SESSION_FLASK_G_KEY, None)
            if existing is None:
                try:
                    existing = self._open_readonly_session()
                except SQLAlchemyError as exc:
                    logger.error(
                        "PostgreSQL connection failure (%s): %s",
                        self._masked_url,
                        type(exc).__name__,
                    )
                    raise DataSourceUnavailableError(
                        "PostgreSQL database connection unavailable."
                    ) from exc
                setattr(g, SESSION_FLASK_G_KEY, existing)
            try:
                yield existing
            except SQLAlchemyError as exc:
                try:
                    existing.rollback()
                except Exception:
                    pass
                logger.error(
                    "PostgreSQL query failure (%s): %s",
                    self._masked_url,
                    type(exc).__name__,
                )
                raise DataSourceUnavailableError(
                    "PostgreSQL database query failed."
                ) from exc
            return

        session: Optional[Session] = None
        try:
            session = self._open_readonly_session()
            yield session
        except SQLAlchemyError as exc:
            if session is not None:
                try:
                    session.rollback()
                except Exception:
                    pass
            logger.error("PostgreSQL query/connection failure (%s): %s", self._masked_url, type(exc).__name__)
            raise DataSourceUnavailableError(
                "PostgreSQL database query failed or connection unavailable."
            ) from exc
        finally:
            if session is not None:
                try:
                    session.rollback()
                except Exception:
                    pass
                session.close()

    def close_request_session(self, _exception: Optional[BaseException] = None) -> None:
        """Unconditionally rollback and close any request-bound read Session."""
        try:
            from flask import g, has_app_context
        except ImportError:
            return
        if not has_app_context():
            return
        session: Optional[Session] = g.pop(SESSION_FLASK_G_KEY, None)
        if session is not None:
            try:
                session.rollback()
            except Exception:
                pass
            finally:
                session.close()

    def dispose(self) -> None:
        """Dispose pooled connections cleanly during app shutdown or test teardown."""
        self._engine.dispose()


def bind_session_teardown(application: object, manager: ReadOnlySessionManager) -> None:
    """Register Flask teardown cleanup so request sessions always return to pool."""
    application.teardown_appcontext(manager.close_request_session)  # type: ignore[attr-defined]
