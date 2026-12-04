"""TechWisee Repository Abstraction Package (Phase 2.2 Steps 3 & 4B)."""

from backend.repositories.exceptions import (
    DataSourceUnavailableError,
    InvalidRepositoryQueryError,
    RepositoryError,
)
from backend.repositories.in_memory import (
    InMemoryOfferRepository,
    InMemoryPriceHistoryRepository,
    InMemoryProductRepository,
)
from backend.repositories.interfaces import (
    OfferRepository,
    PriceHistoryRepository,
    ProductRepository,
)
from backend.repositories.postgres import (
    PostgreSQLOfferRepository,
    PostgreSQLPriceHistoryRepository,
    PostgreSQLProductRepository,
)
from backend.repositories.provider import (
    APP_EXTENSION_KEY,
    DB_MANAGER_EXTENSION_KEY,
    RepositoryContainer,
    create_configured_repositories,
    create_default_repositories,
    create_postgres_repositories,
    get_repositories,
    override_repositories,
    reset_default_repositories,
    resolve_repositories,
)

__all__ = [
    "APP_EXTENSION_KEY",
    "DB_MANAGER_EXTENSION_KEY",
    "DataSourceUnavailableError",
    "InMemoryOfferRepository",
    "InMemoryPriceHistoryRepository",
    "InMemoryProductRepository",
    "InvalidRepositoryQueryError",
    "OfferRepository",
    "PostgreSQLOfferRepository",
    "PostgreSQLPriceHistoryRepository",
    "PostgreSQLProductRepository",
    "PriceHistoryRepository",
    "ProductRepository",
    "RepositoryContainer",
    "RepositoryError",
    "create_configured_repositories",
    "create_default_repositories",
    "create_postgres_repositories",
    "get_repositories",
    "override_repositories",
    "reset_default_repositories",
    "resolve_repositories",
]
