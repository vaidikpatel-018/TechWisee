"""
Repository Interface Contracts (`typing.Protocol`) for TechWisee (Step 3).

Architectural choice:
Uses `@runtime_checkable` `typing.Protocol` interfaces instead of rigid ABC
inheritance so both in-memory implementations and future PostgreSQL/SQLAlchemy/
external adapters can satisfy contracts structurally without coupling business
logic to persistence inheritance trees.

Future Database Readiness Notes (Step 4+):
- Designed for exact-variant identities (`product_id`, optional `family_id`,
  `manufacturer_model`), separated `objective_specs` + `evaluations`, field-level
  provenance, multi-retailer offers with verification/staleness/quarantine states,
  and chronological time-series price observations with batch & paginated query
  shapes so future SQL implementations never require full-table scans.
"""

from datetime import date
from typing import Any, Dict, List, Optional, Protocol, Sequence, Union, runtime_checkable

DateLike = Union[date, str]


@runtime_checkable
class ProductRepository(Protocol):
    """Contract for retrieving canonical product and variant catalog records."""

    def get_metadata(self) -> Dict[str, Any]:
        """Return dataset-level provenance metadata (source, origin, schema, last_updated)."""
        ...

    def get_by_id(
        self,
        product_id: str,
        *,
        include_legacy_specs: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """Retrieve one canonical product record by stable ID, or None if unknown."""
        ...

    def get_by_ids(
        self,
        product_ids: Sequence[str],
        *,
        include_legacy_specs: bool = True,
    ) -> Dict[str, Dict[str, Any]]:
        """Batch-retrieve products in first requested ID order, omitting missing IDs."""
        ...

    def list_by_category(
        self,
        category_id: str,
        *,
        brand: Optional[str] = None,
        max_price: Optional[int] = None,
        offset: int = 0,
        limit: Optional[int] = None,
        include_legacy_specs: bool = True,
    ) -> List[Dict[str, Any]]:
        """Filter in catalogue order, then apply offset and limit."""
        ...

    def list_all(
        self,
        *,
        category_ids: Optional[Sequence[str]] = None,
        brand: Optional[str] = None,
        max_price: Optional[int] = None,
        offset: int = 0,
        limit: Optional[int] = None,
        include_legacy_specs: bool = True,
    ) -> List[Dict[str, Any]]:
        """Filter in catalogue order and paginate. Unpositioned database rows follow by ID."""
        ...

    def count(
        self,
        *,
        category_id: Optional[str] = None,
        brand: Optional[str] = None,
        max_price: Optional[int] = None,
    ) -> int:
        """Count matching products without full serialization overhead."""
        ...

    def get_category_counts(self) -> Dict[str, int]:
        """Return indexed product counts keyed by category ID."""
        ...

    def get_brands_by_category(self, category_id: str) -> List[str]:
        """Return unique brand display names in case-sensitive Unicode code-point order."""
        ...


@runtime_checkable
class OfferRepository(Protocol):
    """Contract for retrieving exact-variant retailer offers and quarantine records."""

    def get_disclosure(self) -> str:
        """Return data-origin disclosure string for stored retailer offers."""
        ...

    def get_variant_offers(
        self,
        product_id: str,
        *,
        include_quarantined: bool = False,
        include_unavailable: bool = True,
        include_stale: bool = True,
        include_unverified: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """Retrieve exact-variant offers bundle for one product, excluding quarantined data by default."""
        ...

    def get_offers_by_product_ids(
        self,
        product_ids: Sequence[str],
        *,
        include_quarantined: bool = False,
        include_unavailable: bool = True,
        include_stale: bool = True,
        include_unverified: bool = True,
    ) -> Dict[str, Dict[str, Any]]:
        """Batch-retrieve offer bundles in first requested ID order, with offers in stored order."""
        ...

    def list_active_variant_entries(
        self,
        *,
        category_ids: Optional[Sequence[str]] = None,
        product_ids: Optional[Sequence[str]] = None,
        offset: int = 0,
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List non-quarantined offer bundles in catalogue order before pagination."""
        ...

    def get_quarantined_entry(self, product_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve quarantined conflict metadata and preserved raw entry if quarantined."""
        ...

    def get_quarantined_by_product_ids(self, product_ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        """Batch-retrieve quarantined entries keyed by product ID."""
        ...

    def count_active_variants(self) -> int:
        """Return number of non-quarantined products with configured offer coverage."""
        ...

    def count_quarantined_variants(self) -> int:
        """Return number of quarantined offer entries."""
        ...


@runtime_checkable
class PriceHistoryRepository(Protocol):
    """Contract for retrieving chronological historical price observations."""

    def get_history(
        self,
        product_id: str,
        *,
        retailer: Optional[str] = None,
        start_date: Optional[DateLike] = None,
        end_date: Optional[DateLike] = None,
        include_quarantined: bool = False,
    ) -> List[Dict[str, Any]]:
        """Order by date and timestamp, with undated-within-day rows first and storage order resolving ties."""
        ...

    def get_histories_by_product_ids(
        self,
        product_ids: Sequence[str],
        *,
        retailer: Optional[str] = None,
        start_date: Optional[DateLike] = None,
        end_date: Optional[DateLike] = None,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Return active series in first requested ID order, omitting series with no matching points."""
        ...

    def get_quarantined_history(self, product_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve quarantined historical price record & conflict rationale, if present."""
        ...

    def get_quarantined_by_product_ids(self, product_ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        """Batch-retrieve quarantined historical records keyed by product ID."""
        ...

    def count_active_series(self) -> int:
        """Return number of non-quarantined products carrying historical price observations."""
        ...

    def count_quarantined_series(self) -> int:
        """Return number of quarantined historical price entries."""
        ...
