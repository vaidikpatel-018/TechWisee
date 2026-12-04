"""
Canonical Storage & Repository Exception Hierarchy for TechWisee.

Defined at top-level `backend.exceptions` (zero internal dependencies) so both
`backend.db.*` and `backend.repositories.*` can raise shared repository exceptions
cleanly without circular imports, and re-exported verbatim by
`backend.repositories.exceptions`.
"""


class RepositoryError(Exception):
    """Base exception for storage and repository failures."""


class InvalidRepositoryQueryError(RepositoryError, ValueError):
    """Raised when callers supply malformed IDs, negative pagination, or invalid date ranges."""


class DataSourceUnavailableError(RepositoryError, RuntimeError):
    """Raised when a configured backing store or data source cannot be read."""
