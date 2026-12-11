"""
Repository Container & Scoped Dependency Provider for TechWisee (Steps 3 & 4B).

Decouples engines and Flask HTTP endpoints cleanly from storage backing details:
- `RepositoryContainer` bundles configured `ProductRepository`, `OfferRepository`,
  and `PriceHistoryRepository` instances.
- `create_default_repositories()` creates the default in-memory demo container.
- `create_postgres_repositories()` creates PostgreSQL read-only snapshot repositories
  without exposing elevated migration or ingestion credentials.
- `create_configured_repositories()` resolves `TECHWISEE_STORAGE_BACKEND` (`memory` default
  or `postgres`), failing closed if PostgreSQL configuration is missing or invalid.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import os
from pathlib import Path
from typing import Iterator, Mapping, Optional, Tuple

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
DB_MANAGER_EXTENSION_KEY = "techwisee_db_session_manager"
PUBLIC_BETA_PREVIEW_MODE = "public-beta"
RESOLVED_PREVIEW_MODE = "public-beta-resolved"
INTEGRATION_PREVIEW_MODE = "public-beta-integration"
DEFAULT_CATALOGUE_MODE = "default"
REAL_ONLY_CATALOGUE_MODE = "real_only"
CATALOGUE_MODES = (DEFAULT_CATALOGUE_MODE, REAL_ONLY_CATALOGUE_MODE)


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


def resolve_catalogue_preview(environ: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """Return opted-in private local catalogue preview mode or None when disabled."""
    env = os.environ if environ is None else environ
    raw = (env.get("TECHWISEE_CATALOGUE_PREVIEW") or "").strip().lower()
    if not raw or raw in {"0", "false", "off", "none"}:
        return None
    if raw in {PUBLIC_BETA_PREVIEW_MODE, RESOLVED_PREVIEW_MODE, INTEGRATION_PREVIEW_MODE}:
        return raw
    raise ValueError(
        f"Unsupported TECHWISEE_CATALOGUE_PREVIEW={raw!r}; "
        f"expected {PUBLIC_BETA_PREVIEW_MODE!r}, {RESOLVED_PREVIEW_MODE!r}, {INTEGRATION_PREVIEW_MODE!r}, or unset."
    )


def create_public_beta_preview_repositories(
    data_dir: Optional[Path] = None,
    *,
    resolved: bool = False,
    integration: bool = False,
) -> RepositoryContainer:
    """Instantiate an isolated in-memory repository container for the private real-catalogue preview."""
    from backend.normalization.public_beta_adapter import RESOLVED_PUBLIC_BETA_DIR, build_preview_products
    from backend.normalization.public_beta_integration import INTEGRATION_PUBLIC_BETA_DIR

    if data_dir is None:
        if integration:
            data_dir = INTEGRATION_PUBLIC_BETA_DIR
        elif resolved:
            data_dir = RESOLVED_PUBLIC_BETA_DIR
    products, meta = build_preview_products(data_dir)
    product_categories = {p["id"]: p["category"] for p in products}
    label = "Integration Public-Beta" if integration else ("Resolved Public-Beta" if resolved else "Public-Beta")
    return RepositoryContainer(
        products=InMemoryProductRepository(
            products,
            data_source=f"TechWisee {label} Private Preview",
            data_origin="external",
            last_updated=str(meta.get("review_date") or "2026-12-08"),
            is_demo_data=False,
            preview_mode=True,
            preview_label=f"{label} · {len(products)} inactive Indian market candidates (local preview only)",
        ),
        offers=InMemoryOfferRepository(
            {},
            {},
            product_categories=product_categories,
            disclosure="Private local catalogue preview — no verified live retailer offers.",
        ),
        price_history=InMemoryPriceHistoryRepository({}, {}),
    )


def resolve_catalogue_mode(environ: Optional[Mapping[str, str]] = None) -> str:
    """Return active runtime catalogue mode ('default' or explicit 'real_only')."""
    from backend.db.config import DatabaseConfigurationError

    env = os.environ if environ is None else environ
    raw = (env.get("TECHWISEE_CATALOGUE_MODE") or "").strip().lower()
    if not raw or raw == DEFAULT_CATALOGUE_MODE:
        return DEFAULT_CATALOGUE_MODE
    if raw in CATALOGUE_MODES:
        return raw
    raise DatabaseConfigurationError(
        f"Unsupported TECHWISEE_CATALOGUE_MODE={raw!r}; expected 'default' or 'real_only'."
    )


def create_postgres_repositories(
    environ: Optional[Mapping[str, str]] = None,
    *,
    config=None,
    catalogue_mode: str = DEFAULT_CATALOGUE_MODE,
) -> Tuple[RepositoryContainer, object]:
    """
    Instantiate PostgreSQL read-only repositories and return `(container, session_manager)`.
    Raises `DatabaseConfigurationError` / `DataSourceUnavailableError` cleanly when misconfigured.
    """
    from backend.db.config import load_runtime_database_config
    from backend.db.session import ReadOnlySessionManager, create_readonly_engine
    from backend.repositories.postgres import (
        PostgreSQLOfferRepository,
        PostgreSQLPriceHistoryRepository,
        PostgreSQLProductRepository,
    )

    cfg = config if config is not None else load_runtime_database_config(environ)
    engine = create_readonly_engine(cfg)
    manager = ReadOnlySessionManager(engine, masked_url=cfg.masked_url)
    container = RepositoryContainer(
        products=PostgreSQLProductRepository(manager, catalogue_mode=catalogue_mode),
        offers=PostgreSQLOfferRepository(manager, catalogue_mode=catalogue_mode),
        price_history=PostgreSQLPriceHistoryRepository(manager, catalogue_mode=catalogue_mode),
    )
    return container, manager


def create_configured_repositories(
    environ: Optional[Mapping[str, str]] = None,
) -> Tuple[RepositoryContainer, Optional[object]]:
    """
    Resolve runtime storage backend (`memory` default or `postgres`) strictly without
    silently falling back to demo data if `postgres` is selected and invalid.
    """
    from backend.db.config import DatabaseConfigurationError, resolve_storage_backend

    backend = resolve_storage_backend(environ)
    preview_mode = resolve_catalogue_preview(environ)
    catalogue_mode = resolve_catalogue_mode(environ)
    if backend == "postgres":
        if preview_mode is not None:
            raise DatabaseConfigurationError(
                "TECHWISEE_CATALOGUE_PREVIEW cannot be enabled when TECHWISEE_STORAGE_BACKEND='postgres'."
            )
        return create_postgres_repositories(environ, catalogue_mode=catalogue_mode)
    if catalogue_mode == REAL_ONLY_CATALOGUE_MODE:
        if preview_mode is not None:
            raise DatabaseConfigurationError(
                "TECHWISEE_CATALOGUE_MODE='real_only' cannot be combined with TECHWISEE_CATALOGUE_PREVIEW."
            )
        return RepositoryContainer(
            products=InMemoryProductRepository(
                [],
                data_source="Approved Real Product Catalog",
                data_origin="external",
                last_updated=None,  # type: ignore[arg-type]
                is_demo_data=False,
                catalogue_mode=REAL_ONLY_CATALOGUE_MODE,
            ),
            offers=InMemoryOfferRepository({}, {}),
            price_history=InMemoryPriceHistoryRepository({}, {}),
        ), None
    if preview_mode is not None:
        return create_public_beta_preview_repositories(
            resolved=preview_mode == RESOLVED_PREVIEW_MODE,
            integration=preview_mode == INTEGRATION_PREVIEW_MODE,
        ), None
    return create_default_repositories(), None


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
