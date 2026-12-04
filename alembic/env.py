"""
Alembic Migration Environment for TechWisee (PostgreSQL Only).

Uses `TECHWISEE_MIGRATION_DATABASE_URL` (or explicit programmatic `sqlalchemy.url`
injection from disposable PostgreSQL tests) without hardcoding credentials or
allowing non-PostgreSQL SQLite dialects.
"""

from logging.config import fileConfig
import os
from typing import Optional

from alembic import context
from sqlalchemy import engine_from_config, pool

from backend.db.config import (
    _normalize_postgresql_url,
    load_migration_database_url,
)
from backend.db.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _resolve_migration_url(*, offline: bool = False) -> str:
    configured = (config.get_main_option("sqlalchemy.url") or "").strip()
    if configured:
        return _normalize_postgresql_url(configured, label="alembic sqlalchemy.url").render_as_string(
            hide_password=False
        )
    env_url = (os.environ.get("TECHWISEE_MIGRATION_DATABASE_URL") or "").strip()
    if env_url:
        return load_migration_database_url(os.environ).render_as_string(hide_password=False)
    if offline:
        # Offline `--sql` generation emits valid PostgreSQL DDL without requiring live DB credentials
        return "postgresql+psycopg://migrator@localhost:5432/techwisee"
    return load_migration_database_url(os.environ).render_as_string(hide_password=False)


def run_migrations_offline() -> None:
    """Emit PostgreSQL SQL DDL scripts offline without opening a DB connection."""
    url = _resolve_migration_url(offline=True)
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run Alembic migrations against a live PostgreSQL engine."""
    existing_conn = config.attributes.get("connection")
    if existing_conn is not None:
        context.configure(
            connection=existing_conn,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    url = _resolve_migration_url(offline=False)
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = url
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        future=True,
    )
    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
                compare_server_default=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
