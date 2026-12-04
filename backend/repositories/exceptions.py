"""
Repository layer exception hierarchy for TechWisee.

Explicitly distinguishes invalid query parameters and data-source failures from
normal empty results (`None`, `[]`, `{}`). Consumers and API handlers must never
silently treat storage/data-source outages as empty catalog matches.
"""


class RepositoryError(Exception):
    """Base exception for storage and repository failures."""


class InvalidRepositoryQueryError(RepositoryError, ValueError):
    """Raised when callers supply malformed IDs, negative pagination, or invalid date ranges."""


class DataSourceUnavailableError(RepositoryError, RuntimeError):
    """Raised when a configured backing store or data source cannot be read."""
