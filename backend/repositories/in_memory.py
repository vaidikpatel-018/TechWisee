"""
Indexed In-Memory Implementations of TechWisee Repository Contracts (Step 3).

Provides the default runtime persistence backing over existing canonical catalog,
Price Radar, and monthly reference price history datasets with:
- One-time index and view construction at initialization (never rebuilding all
  126 canonical records during ordinary queries).
- Defensive `deepcopy` isolation so callers cannot corrupt shared repository state.
- Explicit input & source failure validation cleanly distinct from missing records.
- Default exclusion of quarantined offer/history variant conflicts.
"""

import copy
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from backend.data.catalog import CANONICAL_PRODUCTS, DATA_SOURCE, LAST_UPDATED
from backend.data.compat import SCHEMA_VERSION_STEP2B, build_legacy_specs_view
from backend.data.price_history import DEMO_PRICE_HISTORY, QUARANTINED_PRICE_HISTORY
from backend.data.price_radar import (
    DEMO_PRICE_RADAR,
    QUARANTINED_PRICE_RADAR,
    RADAR_DISCLOSURE,
)
from backend.repositories.exceptions import (
    DataSourceUnavailableError,
    InvalidRepositoryQueryError,
)


def _validate_non_empty_id(value: Any, label: str = "product_id") -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidRepositoryQueryError(f"{label} must be a non-empty string.")
    return value.strip()


def _validate_id_sequence(values: Sequence[str], label: str = "product_ids") -> List[str]:
    if values is None or isinstance(values, (str, bytes)):
        raise InvalidRepositoryQueryError(f"{label} must be a sequence of string identifiers.")
    cleaned: List[str] = []
    seen = set()
    for item in values:
        pid = _validate_non_empty_id(item, label=f"{label} element")
        if pid not in seen:
            seen.add(pid)
            cleaned.append(pid)
    return cleaned


def _validate_pagination(offset: int, limit: Optional[int]) -> Tuple[int, Optional[int]]:
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise InvalidRepositoryQueryError("offset must be an integer >= 0.")
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise InvalidRepositoryQueryError("limit must be a positive integer.")
    return offset, limit


def _parse_date_arg(raw: Optional[Union[date, str]], field_name: str) -> Optional[date]:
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


def _prepare_canonical_pair(raw: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Produce isolated canonical-only and legacy-compatible serialized copies once."""
    base = copy.deepcopy(raw)
    base.pop("specs", None)
    with_legacy = copy.deepcopy(base)
    if "objective_specs" in with_legacy or "evaluations" in with_legacy:
        with_legacy["specs"] = build_legacy_specs_view(with_legacy)
    elif isinstance(raw.get("specs"), dict):
        with_legacy["specs"] = copy.deepcopy(raw["specs"])
    else:
        with_legacy["specs"] = {}
    return base, with_legacy


class InMemoryProductRepository:
    """Indexed in-memory repository storing canonical + compatibility product views."""

    def __init__(
        self,
        products: Optional[Sequence[Dict[str, Any]]] = None,
        *,
        data_source: str = DATA_SOURCE,
        data_origin: str = "demo",
        last_updated: str = LAST_UPDATED,
        schema_version: str = SCHEMA_VERSION_STEP2B,
        is_demo_data: bool = True,
        available: bool = True,
    ) -> None:
        self._available = bool(available)
        self._metadata: Dict[str, Any] = {
            "data_source": data_source,
            "data_origin": data_origin,
            "last_updated": last_updated,
            "schema_version": schema_version,
            "is_demo_data": is_demo_data,
        }
        source_records = CANONICAL_PRODUCTS if products is None else list(products)
        self._ordered_ids: List[str] = []
        self._canonical_by_id: Dict[str, Dict[str, Any]] = {}
        self._legacy_by_id: Dict[str, Dict[str, Any]] = {}
        self._ids_by_category: Dict[str, List[str]] = {}
        self._brands_by_category: Dict[str, List[str]] = {}
        brands_acc: Dict[str, set] = {}

        for raw in source_records:
            pid = _validate_non_empty_id(raw.get("id"), label="product record id")
            if pid in self._canonical_by_id:
                raise DataSourceUnavailableError(f"Duplicate product ID in backing store: {pid}")
            canon_rec, legacy_rec = _prepare_canonical_pair(raw)
            cat = str(canon_rec.get("category") or "")
            brand = str(canon_rec.get("brand") or "").strip()

            self._ordered_ids.append(pid)
            self._canonical_by_id[pid] = canon_rec
            self._legacy_by_id[pid] = legacy_rec
            self._ids_by_category.setdefault(cat, []).append(pid)
            if brand:
                brands_acc.setdefault(cat, set()).add(brand)

        self._brands_by_category = {cat: sorted(bset) for cat, bset in brands_acc.items()}

    def _ensure_available(self) -> None:
        if not self._available:
            raise DataSourceUnavailableError("In-memory product repository is marked unavailable.")

    def get_metadata(self) -> Dict[str, Any]:
        self._ensure_available()
        return copy.deepcopy(self._metadata)

    def get_by_id(
        self,
        product_id: str,
        *,
        include_legacy_specs: bool = True,
    ) -> Optional[Dict[str, Any]]:
        self._ensure_available()
        pid = _validate_non_empty_id(product_id, label="product_id")
        store = self._legacy_by_id if include_legacy_specs else self._canonical_by_id
        rec = store.get(pid)
        return copy.deepcopy(rec) if rec is not None else None

    def get_by_ids(
        self,
        product_ids: Sequence[str],
        *,
        include_legacy_specs: bool = True,
    ) -> Dict[str, Dict[str, Any]]:
        self._ensure_available()
        cleaned = _validate_id_sequence(product_ids)
        store = self._legacy_by_id if include_legacy_specs else self._canonical_by_id
        return {pid: copy.deepcopy(store[pid]) for pid in cleaned if pid in store}

    def _filter_ids(
        self,
        candidate_ids: Sequence[str],
        *,
        brand: Optional[str] = None,
        max_price: Optional[int] = None,
    ) -> List[str]:
        if max_price is not None:
            if isinstance(max_price, bool) or not isinstance(max_price, (int, float)) or max_price < 0:
                raise InvalidRepositoryQueryError("max_price must be a non-negative number.")
        if brand is not None and not isinstance(brand, str):
            raise InvalidRepositoryQueryError("brand filter must be a string.")
        brand_low = brand.strip().lower() if brand and brand.strip() else None

        matched: List[str] = []
        for pid in candidate_ids:
            rec = self._canonical_by_id[pid]
            if brand_low is not None and str(rec.get("brand") or "").lower() != brand_low:
                continue
            if max_price is not None:
                p_val = rec.get("price")
                if p_val is None or p_val > max_price:
                    continue
            matched.append(pid)
        return matched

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
        self._ensure_available()
        cat = _validate_non_empty_id(category_id, label="category_id")
        off, lim = _validate_pagination(offset, limit)
        raw_ids = self._ids_by_category.get(cat, [])
        filtered = self._filter_ids(raw_ids, brand=brand, max_price=max_price)
        window = filtered[off : off + lim] if lim is not None else filtered[off:]
        store = self._legacy_by_id if include_legacy_specs else self._canonical_by_id
        return [copy.deepcopy(store[pid]) for pid in window]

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
        self._ensure_available()
        off, lim = _validate_pagination(offset, limit)
        if category_ids is not None:
            cats = set(_validate_id_sequence(category_ids, label="category_ids"))
            base_ids = [pid for pid in self._ordered_ids if self._canonical_by_id[pid].get("category") in cats]
        else:
            base_ids = self._ordered_ids

        filtered = self._filter_ids(base_ids, brand=brand, max_price=max_price)
        window = filtered[off : off + lim] if lim is not None else filtered[off:]
        store = self._legacy_by_id if include_legacy_specs else self._canonical_by_id
        return [copy.deepcopy(store[pid]) for pid in window]

    def count(
        self,
        *,
        category_id: Optional[str] = None,
        brand: Optional[str] = None,
        max_price: Optional[int] = None,
    ) -> int:
        self._ensure_available()
        if category_id is not None:
            cat = _validate_non_empty_id(category_id, label="category_id")
            base_ids = self._ids_by_category.get(cat, [])
        else:
            base_ids = self._ordered_ids
        if brand is None and max_price is None:
            return len(base_ids)
        return len(self._filter_ids(base_ids, brand=brand, max_price=max_price))

    def get_category_counts(self) -> Dict[str, int]:
        self._ensure_available()
        return {cat: len(ids) for cat, ids in self._ids_by_category.items()}

    def get_brands_by_category(self, category_id: str) -> List[str]:
        self._ensure_available()
        cat = _validate_non_empty_id(category_id, label="category_id")
        return list(self._brands_by_category.get(cat, []))


def _is_offer_available(offer: Dict[str, Any]) -> bool:
    if "is_available" in offer and offer["is_available"] is not None:
        return bool(offer["is_available"])
    low = str(offer.get("availability", "")).lower()
    return "out of stock" not in low and "unavailable" not in low


class InMemoryOfferRepository:
    """Indexed in-memory repository for exact-variant retailer offers & quarantines."""

    def __init__(
        self,
        active_entries: Optional[Dict[str, Dict[str, Any]]] = None,
        quarantined_entries: Optional[Dict[str, Dict[str, Any]]] = None,
        *,
        product_categories: Optional[Dict[str, str]] = None,
        disclosure: str = RADAR_DISCLOSURE,
        currency: str = "INR",
        available: bool = True,
    ) -> None:
        self._available = bool(available)
        self._disclosure = disclosure
        self._currency = currency

        raw_active = DEMO_PRICE_RADAR if active_entries is None else active_entries
        raw_quarantined = QUARANTINED_PRICE_RADAR if quarantined_entries is None else quarantined_entries

        if product_categories is not None:
            self._category_by_pid = dict(product_categories)
        else:
            self._category_by_pid = {c["id"]: c["category"] for c in CANONICAL_PRODUCTS}

        self._active_order: List[str] = []
        self._active_by_pid: Dict[str, Dict[str, Any]] = {}
        for pid, entry in raw_active.items():
            clean_pid = _validate_non_empty_id(pid, label="offer entry product_id")
            offers_norm: List[Dict[str, Any]] = []
            for o in entry.get("offers", []):
                norm_o = copy.deepcopy(dict(o))
                norm_o.setdefault("currency", currency)
                offers_norm.append(norm_o)
            self._active_order.append(clean_pid)
            self._active_by_pid[clean_pid] = {
                "product_id": clean_pid,
                "variant_label": entry.get("variant_label"),
                "currency": entry.get("currency", currency),
                "status": "active",
                "is_quarantined": False,
                "offers": offers_norm,
            }

        self._quarantined_by_pid: Dict[str, Dict[str, Any]] = {
            _validate_non_empty_id(pid, label="quarantined offer product_id"): copy.deepcopy(dict(entry))
            for pid, entry in raw_quarantined.items()
        }

    def _ensure_available(self) -> None:
        if not self._available:
            raise DataSourceUnavailableError("In-memory offer repository is marked unavailable.")

    def get_disclosure(self) -> str:
        self._ensure_available()
        return self._disclosure

    @staticmethod
    def _filter_offers(
        offers: List[Dict[str, Any]],
        *,
        include_unavailable: bool,
        include_stale: bool,
        include_unverified: bool,
    ) -> List[Dict[str, Any]]:
        filtered: List[Dict[str, Any]] = []
        for o in offers:
            verification = str(o.get("offer_verification", "unverified")).lower()
            is_avail = _is_offer_available(o)
            if not include_unavailable and (not is_avail or verification == "unavailable"):
                continue
            if not include_stale and (verification == "stale" or bool(o.get("is_stale"))):
                continue
            if not include_unverified and verification == "unverified":
                continue
            filtered.append(o)
        return filtered

    def get_variant_offers(
        self,
        product_id: str,
        *,
        include_quarantined: bool = False,
        include_unavailable: bool = True,
        include_stale: bool = True,
        include_unverified: bool = True,
    ) -> Optional[Dict[str, Any]]:
        self._ensure_available()
        pid = _validate_non_empty_id(product_id, label="product_id")
        active = self._active_by_pid.get(pid)
        if active is not None:
            copied = copy.deepcopy(active)
            copied["offers"] = self._filter_offers(
                copied["offers"],
                include_unavailable=include_unavailable,
                include_stale=include_stale,
                include_unverified=include_unverified,
            )
            return copied
        if include_quarantined and pid in self._quarantined_by_pid:
            q = copy.deepcopy(self._quarantined_by_pid[pid])
            orig = q.get("original_entry") or {}
            offers_norm = []
            for o in orig.get("offers", []):
                norm_o = copy.deepcopy(dict(o))
                norm_o.setdefault("currency", self._currency)
                offers_norm.append(norm_o)
            return {
                "product_id": pid,
                "variant_label": orig.get("variant_label"),
                "currency": self._currency,
                "status": "quarantined",
                "is_quarantined": True,
                "quarantine_reason": q.get("conflict_reason"),
                "conflicting_fields": list(q.get("conflicting_fields") or []),
                "offers": self._filter_offers(
                    offers_norm,
                    include_unavailable=include_unavailable,
                    include_stale=include_stale,
                    include_unverified=include_unverified,
                ),
            }
        return None

    def get_offers_by_product_ids(
        self,
        product_ids: Sequence[str],
        *,
        include_quarantined: bool = False,
        include_unavailable: bool = True,
        include_stale: bool = True,
        include_unverified: bool = True,
    ) -> Dict[str, Dict[str, Any]]:
        self._ensure_available()
        cleaned = _validate_id_sequence(product_ids)
        out: Dict[str, Dict[str, Any]] = {}
        for pid in cleaned:
            entry = self.get_variant_offers(
                pid,
                include_quarantined=include_quarantined,
                include_unavailable=include_unavailable,
                include_stale=include_stale,
                include_unverified=include_unverified,
            )
            if entry is not None:
                out[pid] = entry
        return out

    def list_active_variant_entries(
        self,
        *,
        category_ids: Optional[Sequence[str]] = None,
        product_ids: Optional[Sequence[str]] = None,
        offset: int = 0,
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        self._ensure_available()
        off, lim = _validate_pagination(offset, limit)
        cat_filter = set(_validate_id_sequence(category_ids, label="category_ids")) if category_ids is not None else None
        pid_filter = set(_validate_id_sequence(product_ids, label="product_ids")) if product_ids is not None else None

        matched_pids: List[str] = []
        for pid in self._active_order:
            if pid_filter is not None and pid not in pid_filter:
                continue
            if cat_filter is not None and self._category_by_pid.get(pid) not in cat_filter:
                continue
            matched_pids.append(pid)

        window = matched_pids[off : off + lim] if lim is not None else matched_pids[off:]
        return [copy.deepcopy(self._active_by_pid[pid]) for pid in window]

    def get_quarantined_entry(self, product_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_available()
        pid = _validate_non_empty_id(product_id, label="product_id")
        entry = self._quarantined_by_pid.get(pid)
        return copy.deepcopy(entry) if entry is not None else None

    def get_quarantined_by_product_ids(self, product_ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        self._ensure_available()
        cleaned = _validate_id_sequence(product_ids)
        return {pid: copy.deepcopy(self._quarantined_by_pid[pid]) for pid in cleaned if pid in self._quarantined_by_pid}

    def count_active_variants(self) -> int:
        self._ensure_available()
        return len(self._active_by_pid)

    def count_quarantined_variants(self) -> int:
        self._ensure_available()
        return len(self._quarantined_by_pid)


class InMemoryPriceHistoryRepository:
    """Indexed in-memory repository storing chronological historical price points."""

    def __init__(
        self,
        active_series: Optional[Dict[str, Sequence[Dict[str, Any]]]] = None,
        quarantined_series: Optional[Dict[str, Dict[str, Any]]] = None,
        *,
        data_origin: str = "demo",
        currency: str = "INR",
        available: bool = True,
    ) -> None:
        self._available = bool(available)
        raw_active = DEMO_PRICE_HISTORY if active_series is None else active_series
        raw_quarantined = QUARANTINED_PRICE_HISTORY if quarantined_series is None else quarantined_series

        self._active_by_pid: Dict[str, List[Dict[str, Any]]] = {}
        for pid, points in raw_active.items():
            clean_pid = _validate_non_empty_id(pid, label="history product_id")
            normalized = []
            for pt in points:
                item = copy.deepcopy(dict(pt))
                # Preserve honest gaps cleanly: never invent missing retailer identity
                item.setdefault("retailer", None)
                item.setdefault("currency", currency)
                item.setdefault("data_origin", data_origin)
                item.setdefault("verification_status", "unverified")
                normalized.append(item)
            normalized.sort(key=lambda pt: (int(pt["year"]), int(pt["month"])))
            self._active_by_pid[clean_pid] = normalized

        self._quarantined_by_pid: Dict[str, Dict[str, Any]] = {}
        for pid, q_entry in raw_quarantined.items():
            clean_pid = _validate_non_empty_id(pid, label="quarantined history product_id")
            q_copy = copy.deepcopy(dict(q_entry))
            if isinstance(q_copy.get("history"), list):
                q_copy["history"].sort(key=lambda pt: (int(pt["year"]), int(pt["month"])))
            self._quarantined_by_pid[clean_pid] = q_copy

    def _ensure_available(self) -> None:
        if not self._available:
            raise DataSourceUnavailableError("In-memory price history repository is marked unavailable.")

    def get_history(
        self,
        product_id: str,
        *,
        retailer: Optional[str] = None,
        start_date: Optional[Union[date, str]] = None,
        end_date: Optional[Union[date, str]] = None,
        include_quarantined: bool = False,
    ) -> List[Dict[str, Any]]:
        self._ensure_available()
        pid = _validate_non_empty_id(product_id, label="product_id")
        start_d = _parse_date_arg(start_date, "start_date")
        end_d = _parse_date_arg(end_date, "end_date")
        if start_d is not None and end_d is not None and start_d > end_d:
            raise InvalidRepositoryQueryError("start_date cannot be after end_date.")
        if retailer is not None and not isinstance(retailer, str):
            raise InvalidRepositoryQueryError("retailer filter must be a string.")
        retailer_low = retailer.strip().lower() if retailer and retailer.strip() else None

        points = self._active_by_pid.get(pid)
        if points is None and include_quarantined and pid in self._quarantined_by_pid:
            points = self._quarantined_by_pid[pid].get("history", [])
        if not points:
            return []

        start_ym = (start_d.year, start_d.month) if start_d is not None else None
        end_ym = (end_d.year, end_d.month) if end_d is not None else None

        result: List[Dict[str, Any]] = []
        for pt in points:
            ym = (int(pt["year"]), int(pt["month"]))
            if start_ym is not None and ym < start_ym:
                continue
            if end_ym is not None and ym > end_ym:
                continue
            if retailer_low is not None:
                pt_ret = pt.get("retailer")
                if not pt_ret or str(pt_ret).strip().lower() != retailer_low:
                    continue
            result.append(copy.deepcopy(pt))
        return result

    def get_histories_by_product_ids(
        self,
        product_ids: Sequence[str],
        *,
        retailer: Optional[str] = None,
        start_date: Optional[Union[date, str]] = None,
        end_date: Optional[Union[date, str]] = None,
    ) -> Dict[str, List[Dict[str, Any]]]:
        self._ensure_available()
        cleaned = _validate_id_sequence(product_ids)
        return {
            pid: self.get_history(pid, retailer=retailer, start_date=start_date, end_date=end_date)
            for pid in cleaned
            if pid in self._active_by_pid
        }

    def get_quarantined_history(self, product_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_available()
        pid = _validate_non_empty_id(product_id, label="product_id")
        entry = self._quarantined_by_pid.get(pid)
        return copy.deepcopy(entry) if entry is not None else None

    def get_quarantined_by_product_ids(self, product_ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        self._ensure_available()
        cleaned = _validate_id_sequence(product_ids)
        return {pid: copy.deepcopy(self._quarantined_by_pid[pid]) for pid in cleaned if pid in self._quarantined_by_pid}

    def count_active_series(self) -> int:
        self._ensure_available()
        return len(self._active_by_pid)

    def count_quarantined_series(self) -> int:
        self._ensure_available()
        return len(self._quarantined_by_pid)
