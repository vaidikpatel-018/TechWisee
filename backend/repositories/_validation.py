"""
Shared Query Argument Validators for TechWisee Repositories.

Reused identically by both `InMemory*Repository` and `PostgreSQL*Repository`
so malformed identifiers, invalid pagination bounds, and inverted date ranges
always raise `InvalidRepositoryQueryError` before hitting storage.
"""

from datetime import date, datetime
from typing import Any, List, Optional, Sequence, Tuple, Union

from backend.repositories.exceptions import InvalidRepositoryQueryError


def validate_non_empty_id(value: Any, label: str = "product_id") -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidRepositoryQueryError(f"{label} must be a non-empty string.")
    return value.strip()


def validate_id_sequence(values: Sequence[str], label: str = "product_ids") -> List[str]:
    if values is None or isinstance(values, (str, bytes)):
        raise InvalidRepositoryQueryError(f"{label} must be a sequence of string identifiers.")
    cleaned: List[str] = []
    seen = set()
    for item in values:
        pid = validate_non_empty_id(item, label=f"{label} element")
        if pid not in seen:
            seen.add(pid)
            cleaned.append(pid)
    return cleaned


def validate_pagination(offset: int, limit: Optional[int]) -> Tuple[int, Optional[int]]:
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise InvalidRepositoryQueryError("offset must be an integer >= 0.")
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise InvalidRepositoryQueryError("limit must be a positive integer.")
    return offset, limit


def validate_max_price(max_price: Optional[Union[int, float]]) -> Optional[Union[int, float]]:
    if max_price is None:
        return None
    if isinstance(max_price, bool) or not isinstance(max_price, (int, float)) or max_price < 0:
        raise InvalidRepositoryQueryError("max_price must be a non-negative number.")
    return max_price


def validate_optional_string_filter(value: Optional[str], field_name: str) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidRepositoryQueryError(f"{field_name} filter must be a string.")
    stripped = value.strip().lower()
    return stripped or None


def parse_date_arg(raw: Optional[Union[date, str]], field_name: str) -> Optional[date]:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        raise InvalidRepositoryQueryError(f"{field_name} must be a date or ISO YYYY-MM-DD string.")
    text = raw.strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise InvalidRepositoryQueryError(f"Invalid {field_name} date: {raw!r}") from exc
