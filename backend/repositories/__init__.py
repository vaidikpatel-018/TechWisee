"""TechWisee Repository Abstraction Package (Phase 2.2 Step 3)."""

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
from backend.repositories.provider import (
    APP_EXTENSION_KEY,
    RepositoryContainer,
    create_default_repositories,
    get_repositories,
    override_repositories,
    reset_default_repositories,
    resolve_repositories,
)

__all__ = [
    "APP_EXTENSION_KEY",
    "DataSourceUnavailableError",
    "InMemoryOfferRepository",
    "InMemoryPriceHistoryRepository",
    "InMemoryProductRepository",
    "InvalidRepositoryQueryError",
    "OfferRepository",
    "PriceHistoryRepository",
    "ProductRepository",
    "RepositoryContainer",
    "RepositoryError",
    "create_default_repositories",
    "get_repositories",
    "override_repositories",
    "reset_default_repositories",
    "resolve_repositories",
]
