"""
Repository layer exception hierarchy for TechWisee.

Re-exports canonical exceptions from `backend.exceptions` cleanly so existing imports
from `backend.repositories.exceptions` receive identical exception classes.
"""

from backend.exceptions import (
    DataSourceUnavailableError,
    InvalidRepositoryQueryError,
    RepositoryError,
)

__all__ = [
    "DataSourceUnavailableError",
    "InvalidRepositoryQueryError",
    "RepositoryError",
]
