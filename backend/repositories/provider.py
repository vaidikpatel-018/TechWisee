"""
Repository Container & Scoped Dependency Provider for TechWisee (Step 3).

Decouples engines and Flask HTTP endpoints cleanly from hardcoded global modules
without introducing database-specific libraries or uncontrolled mutable globals:
- `RepositoryContainer` bundles configured `ProductRepository`, `OfferRepository`,
  and `PriceHistoryRepository` instances.
- `resolve_repositories()` selects repositories cleanly in order:
  1. Explicit per-call `repositories` / single-repo dependency parameters.
  2. Active `contextvars` test/request override (`override_repositories(...)`).
  3. Flask `current_app.extensions["techwisee_repositories"]` when inside an app context.
  4. Lazily initialized default `InMemory*Repository` container.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Iterator, Optional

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

APP_EXTENSION_KEY = "techwisee_repositories"


@dataclass(frozen=True)
class RepositoryContainer:
    """Immutable dependency bundle passed cleanly into Flask apps and backend engines."""

    products: ProductRepository
    offers: OfferRepository
    price_history: PriceHistoryRepository

    def __post_init__(self) -> None:
        if not isinstance(self.products, ProductRepository):
            raise TypeError("products must implement ProductRepository protocol.")
        if not isinstance(self.offers, OfferRepository):
            raise TypeError("offers must implement OfferRepository protocol.")
        if not isinstance(self.price_history, PriceHistoryRepository):
            raise TypeError("price_history must implement PriceHistoryRepository protocol.")


_DEFAULT_CONTAINER: Optional[RepositoryContainer] = None
_ACTIVE_OVERRIDE: ContextVar[Optional[RepositoryContainer]] = ContextVar(
    "techwisee_active_repositories",
    default=None,
)


def create_default_repositories() -> RepositoryContainer:
    """Instantiate a fresh default in-memory repository container backed by demo datasets."""
    return RepositoryContainer(
        products=InMemoryProductRepository(),
        offers=InMemoryOfferRepository(),
        price_history=InMemoryPriceHistoryRepository(),
    )


def get_repositories() -> RepositoryContainer:
    """Return active scoped repositories (override -> Flask app -> cached default)."""
    scoped = _ACTIVE_OVERRIDE.get()
    if scoped is not None:
        return scoped

    try:
        from flask import current_app, has_app_context

        if has_app_context():
            ext = current_app.extensions.get(APP_EXTENSION_KEY)
            if isinstance(ext, RepositoryContainer):
                return ext
    except ImportError:
        pass

    global _DEFAULT_CONTAINER
    if _DEFAULT_CONTAINER is None:
        _DEFAULT_CONTAINER = create_default_repositories()
    return _DEFAULT_CONTAINER


def reset_default_repositories() -> None:
    """Reset the cached default container (useful only in isolated test teardowns)."""
    global _DEFAULT_CONTAINER
    _DEFAULT_CONTAINER = None


@contextmanager
def override_repositories(container: RepositoryContainer) -> Iterator[RepositoryContainer]:
    """Context-managed scoped dependency replacement for deterministic synthetic testing."""
    token = _ACTIVE_OVERRIDE.set(container)
    try:
        yield container
    finally:
        _ACTIVE_OVERRIDE.reset(token)


def resolve_repositories(
    repositories: Optional[RepositoryContainer] = None,
    *,
    product_repo: Optional[ProductRepository] = None,
    offer_repo: Optional[OfferRepository] = None,
    history_repo: Optional[PriceHistoryRepository] = None,
) -> RepositoryContainer:
    """Resolve effective repository dependencies cleanly while honoring partial overrides."""
    base = repositories if repositories is not None else get_repositories()
    if product_repo is None and offer_repo is None and history_repo is None:
        return base
    return RepositoryContainer(
        products=product_repo if product_repo is not None else base.products,
        offers=offer_repo if offer_repo is not None else base.offers,
        price_history=history_repo if history_repo is not None else base.price_history,
    )
